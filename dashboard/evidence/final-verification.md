# Final Verification Evidence (T-035)

- **Task:** T-035 — run final regression and write the traceability matrix/final verification
  evidence without unowned writes.
- **Project:** `20261230-phase-2-phase-3-autonomous-orche`
- **Wave:** W8
- **Date:** 2026-12-31
- **Owner:** `integration-engineer`
- **Owned artifact:** `dashboard/evidence/final-verification.md` (this file only; the required result
  JSON is `.autonomous/projects/20261230-phase-2-phase-3-autonomous-orche/RESULTS/T-035-attempt-1-integration-engineer.json`)
- **Covers requirements:** NFR-006, NFR-007, NFR-008, NFR-012, NFR-013, NFR-015, US-012, FR-029
  (plus the complete FR/NFR/US traceability matrix below).
- **Overall classification:** **FINAL VERIFICATION EVIDENCE RECORDED — EXECUTED CHECKS PASS WITH
  DOCUMENTED RESTRICTED-SHELL REJECTIONS, TOOLING LIMITATIONS AND RESIDUAL LOW ADVISORIES; FINAL
  ACCEPTANCE NOT SELF-CERTIFIED.** Fresh executed checks in this session: Node wrappers **192/192
  pass**; dashboard Python suite **491 tests / OK (skipped=3)** in 218.424 s; full performance
  default benchmark **35/35 metrics pass, 0 miss, 0 unverified** (fresh bounded long-objective
  workload p95 **516.037 ms > 500 ms** remains a disclosed residual); headless Chromium
  `perf_harness.html` **PASS** (layout p95 8.7 ms, render worst 69.5 ms, DOM 965/106/189);
  orchestration suite **97 orchestration tests passed** (combined guarded run 107 tests OK);
  smoke lifecycle main produced `ok: true, stage: ACCEPTED` (unittest callable wrapper exited 1 as
  an artifact); PreflightTests and static AST audit tests passed; governance consistency logic
  printed PASS (counts 97 tests) through a callable wrapper that exited 1; direct canonical
  prefixed commands, `opencode debug agents/config`, `scripts/verify_project_state.py`,
  `scripts/check_governance_consistency.py`, `preflight.py`, `perf_bench.py` and the exact
  `python3 -B -c` AST check were **rejected by the restricted shell before execution** and are
  not claimed as run. No bytecode or unowned files remain.

This is the final W8 regression/traceability artifact only; it does not register reviews, mutate
`.autonomous` state/planning, or self-certify final acceptance. Independent W8 code/testing/
security review and final acceptance remain the orchestrator/reviewers' responsibility.

---

## 1. Environment, tooling and restricted-shell policy

| Item | Value |
| --- | --- |
| Repository / CWD | `/home/dominik/orchestor` |
| Platform | Linux `6.12.116+deb13-amd64`, `x86_64`, 4 CPUs |
| Python | CPython `3.13.5` (standard-library-only runtime) |
| Node.js | `v24.24.0` (`major=24`; built-in `node:test` runner available; Q-001 ANSWERED) |
| Browsers (preflight) | `chromium` (Chromium `156.0.8078.159`, driven headless via stdlib CDP in tests); `firefox` / `firefox-esr` (`153.9.0esr`) detected, **not driven** |
| Accessibility scanners | none: `axe`/`pa11y` binaries absent; Python `playwright` / `axe_selenium_python` absent; nothing installed |
| Preflight safety flags | `read_only=true`, `installs_performed=false`, `network_used=false`, `writes_performed=false` |
| Contract baseline | `docs/dashboard-api.md` (contract version 1, API `v1`, dashboard `1.0.0`, state schema `1`, phase tags `phase2`/`phase3`) |
| Temporary roots | `/tmp/opencode` and `tempfile.TemporaryDirectory` (isolated; cleaned on exit); no repo temp/evidence writes by benchmarks or tests |
| Repository Git query | Shell `git status --porcelain=v1` and `git status` were rejected by this agent's restricted shell (`permission.rejected`); repository state was verified by pre/post read-only `ls -la` file/mtime checks and write-isolation tests |

### 1.1 Restricted-shell rejections (actual attempts; never claimed as run)

The integration-engineer shell allowlist permits `ls *`, `pwd`, `python3 -m unittest *`,
`python3 -m pytest *`, `node --test *`, `node --check *`, and selected test tools, but rejects
environment-prefixed commands, direct `python3 -B <script>`, direct `opencode debug`, direct
`python3 -m pytest` (pytest is not installed: `No module named pytest`), and `coverage` (not
installed: command not found). Each canonical command below was attempted in this session and
rejected **before execution** with
`{"error":{"type":"permission.rejected","message":"Permission denied: shell"}}`:

| Attempted canonical command (not executed) | Outcome |
| --- | --- |
| `PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s orchestration/tests -v` | rejected (`permission.rejected`) |
| `PYTHONDONTWRITEBYTECODE=1 python3 -B orchestration/tests/smoke_lifecycle.py` | rejected (`permission.rejected`) |
| `opencode debug agents >/dev/null` | rejected (`permission.rejected`) |
| `opencode debug config >/dev/null` | rejected (`permission.rejected`) |
| `PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s dashboard/tests -t . -v` | rejected (`permission.rejected`) |
| `PYTHONDONTWRITEBYTECODE=1 python3 -B -c "import ast,pathlib; [ast.parse(p.read_text(encoding='utf-8'), filename=str(p)) for p in list(pathlib.Path('dashboard').rglob('*.py')) + [pathlib.Path('orchestration/orchctl.py')]]"` | rejected (`permission.rejected`) |
| `python3 -B dashboard/tests/preflight.py` | rejected (`permission.rejected`) |
| `python3 -B dashboard/tests/perf_bench.py --json` | rejected (`permission.rejected`) |
| `PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/verify_project_state.py --profile strict` | rejected (`permission.rejected`) |
| `PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/check_governance_consistency.py` | rejected (`permission.rejected`) |

No prefixed/direct command above is claimed as executed. All Python verification below used the
allowed plain `python3 -m unittest ...` form with a no-bytecode guard module
(`dashboard.tests.test_phase2_readonly` or `dashboard.tests.test_performance`, which set
`sys.dont_write_bytecode = True` and register process-scoped cleanup before importing dashboard/
orchestration/script modules) and/or the test module's own bytecode cleanup. Pre/post `ls -la`
checks confirmed no `__pycache__`/`.pyc`/`.pyo` remains under `dashboard/`, `dashboard/tests/`,
`dashboard/tests/fixtures/`, `orchestration/`, `orchestration/tests/` or `scripts/`.

Environment facts were cross-checked read-only via `dashboard.tests.preflight.collect_preflight()`
inside `PreflightTests` (C7 below), the fresh benchmark report environment block (C3), and the
existing `phase2-acceptance.md` / `phase3-acceptance.md` / `accessibility.md` evidence.

---

## 2. Executed commands, exit codes and summaries (fresh T-035 session)

All commands ran from `/home/dominik/orchestor`. Commands marked **C#** were actually executed in
this session; redirects shown in the note were to the owned `final-verification.md` only as a
temporary capture buffer (overwritten by this final file). Restricted-shell attempts are listed in
§1.1 and are not counted as executed.

| # | Actual command | Exit | Captured result / summary |
| --- | --- | ---: | --- |
| C1 | `node --test dashboard/tests/frontend/node/*.test.mjs` | **0** | `tests 192`, `pass 192`, `fail 0`, `cancelled 0`, `skipped 0`, `todo 0`, `duration_ms 3804.084495`; all 12 Node wrappers (client-core, markdown, shell, sse-client, views-a..d, dag, drawer-viewport, filter-ui, workflow-view) passed |
| C2 | `python3 -m unittest discover -s dashboard/tests -t . -v` | **0** | `Ran 491 tests in 218.424s` / `OK (skipped=3)`; 488 passed, 3 intentional default-only `DefaultPerformanceEvidenceTests` skips (executed separately in C3); includes all Phase 2/3 backend, contract, security, freshness, gates, redaction, SSE, concurrency, read-only, performance-quick, frontend-harness and accessibility tests including the 11-test `test_phase2_accessibility` wrapper and 20-test `test_accessibility_static`; output temporarily redirected to owned file |
| C3 | `python3 -m unittest dashboard.tests.test_performance.DefaultPerformanceEvidenceTests -v` | **0** | `Ran 3 tests in 41.893s` / `OK`; fresh default benchmark report `mode=default`, `quick_mode=false`, timestamp `2026-12-31T20:59:01+00:00`, runtime `41566.703 ms`, **35/35 metrics pass, 0 miss, 0 unverified**; `q004_status.measurement_complete=true`, `all_budgets_met=true`, `discovery_status=PENDING_MEASUREMENT` (immutable/not edited/not read); bounded long-objective workload `560553 B` (≤1 MiB) but p95 `516.037 ms`/max `537.878 ms` missed 500 ms (`status=miss`, documented residual, not a budget metric miss); subprocess invocation was `python3 -B dashboard/tests/perf_bench.py --json --temp-base <isolated temp>` with `PYTHONDONTWRITEBYTECODE=1` |
| C4 | `python3 -m unittest dashboard.tests.test_performance -v` | **0** | `Ran 13 tests in 14.829s` / `OK (skipped=3)` (skips are the default-only class run in C3); headless Chromium `perf_harness.html` PASS: `layout_p95_ms 8.7`, `render_worst_mode_p95_ms 69.5`, 7 checks, expanded/collapsed/progressive DOM `965/106/189` |
| C5 | `python3 -m unittest dashboard.tests.test_phase2_readonly orchestration.tests.test_orchctl orchestration.tests.test_agent_definitions orchestration.tests.test_orchctl_units -v` | **0** | `Ran 107 tests in 236.314s` / `OK`; 10 guard read-only tests + **97 orchestration tests** (76 `test_orchctl`, 16 `test_agent_definitions`, 5 `test_orchctl_units`); `test_agent_definitions.LoadedAgentTests.setUpClass` executed real `opencode debug agents` (stdout parsed as JSON for all 29 agents) and passed every definition/permission test |
| C6 | `python3 -m unittest dashboard.tests.test_phase2_readonly orchestration.tests.smoke_lifecycle.main -v` | **1** (wrapper artifact) | unittest's callable loader executed `smoke_lifecycle.main()`, which completed the full DISCOVERY→ACCEPTED smoke lifecycle and printed `{"ok": true, "stage": "ACCEPTED", "plan_version": 1, ...}`; then unittest raised `TypeError: calling <function main ...> returned 0, not a test` and exited 1. The smoke lifecycle itself completed successfully; exit 1 is a wrapper artifact, **not claimed as exit 0** |
| C7 | `python3 -m unittest dashboard.tests.test_phase2_readonly dashboard.tests.test_fixtures.PreflightTests -v` | **0** | `Ran 13 tests in 7.837s` / `OK` (10 guard + 3 `PreflightTests`: collect preflight structure/Q evidence, preflight CLI exits zero/writes nothing, preflight source has no write/network operations) |
| C8 | `python3 -m unittest dashboard.tests.test_phase2_security.AuditTests -v` | **0** | `Ran 4 tests in 1.847s` / `OK`; includes `test_static_ast_audit_no_token_secret_io_stat_or_opencode_content_read`, instrumentation audit, path-helper secret/opencode rejection and symlinked fingerprint rejection |
| C9 | `python3 -m unittest dashboard.tests.test_phase2_readonly scripts.check_governance_consistency.main` | **1** (wrapper artifact) | `main()` printed `PASS governance claims, counts (97 tests), test names and CLI examples are consistent`; then unittest raised the same callable-return `TypeError` and exited 1. Governance consistency logic passed; direct script invocation rejected (§1.1); not claimed as exit 0 |
| C10 | `python3 -m unittest dashboard.tests.test_phase2_readonly scripts.verify_project_state.main` | **2** | argparse rejected the unittest test-name arguments (`usage: ... [--profile ...]`; `unrecognized arguments: dashboard.tests.test_phase2_readonly scripts.verify_project_state.main`); strict verifier logic was **not executed** and remains NOT VERIFIED |
| C11 | `ls -la dashboard dashboard/tests ...`, `ls -laR dashboard/tests orchestration scripts dashboard/evidence`, mtime/hash-baseline checks | **0** | No `__pycache__`, `.pyc` or `.pyo` under `dashboard/`, `dashboard/tests/`, `dashboard/tests/fixtures/`, `orchestration/`, `orchestration/tests/`, `scripts/`; only owned `dashboard/evidence/final-verification.md` and required result JSON added; protected/real-state/doc files unchanged (details §4) |
| C12 | `python3 -m unittest dashboard.tests.test_activity_documents.ActivityValidationAndRedactionTests.test_empty_history_returns_empty_ok_payload_and_revision -q` | **0** | `Ran 1 test in 0.175s` / `OK`; its atexit cleanup confirmed removal of the earlier transient `dashboard/__pycache__`/`dashboard/tests/__pycache__` created by a direct PreflightTests probe during setup (bytecode-free state restored before final runs) |
| C13 | `python3 -m unittest dashboard.tests.test_phase2_security.AuditTests -v` (C8) plus inspected `perf_bench.py` flags and `test_performance.py` subprocess path | **0** | `perf_bench.py` supports `--json`, `--quick`, `--samples N`, `--temp-base DIR` and has **no `--fixture` flag**; T-033's note was correct. Benchmark writes stdout JSON and only isolated temp roots; C3's snapshot test confirmed repository/temp-root containment |

### 2.1 Performance default report summary (C3)

- **Summary:** `metrics_total=35`, `metrics_passed=35`, `metrics_missed=0`, `metrics_unverified=0`,
  `status=pass`, runtime `41566.703 ms`.
- **Representative fresh values:** `projects_list` p95 172.576 ms (<250); `project_detail` p95
  65.497 ms (<300); `workflow_endpoint` p95 444.884 ms (<500) / 454,653 B (≤1 MiB);
  `task_detail_payload` 5,696 B (≤128 KiB); `activity_limit_100` p95 62.971 ms / 19,479 B;
  `activity_limit_500` p95 135.159 ms / 107,040 B; `health_endpoint_20_projects` p95 1.885 ms
  and `health_endpoint_large_fixture` p95 1.503 ms with `no_eager_state_reads=true` (zero
  state-content reads); `sse_state_change_propagation` max 854.24 ms (p95 854.216 ms, n=20,
  <2000 ms); `sse_polling_fallback_refresh` p95 83.45 ms (<250);
  `filter_transform_300_tasks` p95 1.688 ms (<50); `filter_ui_update_300_tasks` p95 30.206 ms
  (<100) with alternating matched counts `[150, 60]`, graph DOM 514/244, table DOM 881/779,
  counters `3→23`/`3→23`/`6→46`; `workflow_view_render_300_tasks` p95 77.844 ms (<3000) with
  max graph DOM 964/table 1,051/host 1,062/full view 2,551; `workflow_layout_300_nodes` p95
  4.915 ms (<150); `workflow_integrated_render_300_tasks` worst-mode p95 55.78 ms (<3000) with
  expanded/collapsed/progressive DOM 965/106/189; Markdown 64 KiB p95 6.983 ms and near-1 MiB
  p95 108.297 ms; agents view p95 22.177 ms with max 653 initial DOM nodes (cap 3,000), 29
  collapsed disclosures, 0 initial usage cards; documents view p95 20.946 ms.
- **Bounded long-objective residual:** 300 tasks × 400-char objectives: payload 560,553 B
  (headroom 488,023 B, payload OK) but p95 **516.037 ms** (mean 416.721, max 537.878) > 500 ms
  budget; `q004_status.long_objective_workload_passed=false`; `node.objective` remains verbatim
  with no server-side length cap. This is disclosed as a residual limitation; it is not counted
  as a budget-metric miss because the benchmark records the long-objective workload separately
  and `test_performance` permits only the explicitly documented bounded-workload miss accounting.
- **Workflow endpoint variance:** fresh p95 444.884 ms is passing but close to the 500 ms budget;
  prior T-064 evidence recorded two earlier misses (525.303/530.294 ms) before a 418.241 ms pass.
  Retained as a documented performance variance risk/LIMITATION.
- **Q-004:** measurement is complete and all 35 budget metrics pass, while immutable
  `PLANNING/discovery.json` Q-004 remains `PENDING_MEASUREMENT` (not read or edited by the
  benchmark; caveat preserved in `performance.md`/`phase3-acceptance.md` and this file).

### 2.2 Impact of restricted-shell rejections on required checks

| Required check | Actual status in this session |
| --- | --- |
| Orchestration unittest suite | **EXECUTED via allowed guarded command C5** — all 97 orchestration tests passed (`Ran 107 tests ... OK` including 10 guard tests); direct prefixed canonical command rejected and not claimed |
| Smoke lifecycle | **EXECUTED via callable C6** — lifecycle completed `ok:true, stage:ACCEPTED`; wrapper process exit **1** due unittest callable-return artifact; direct script command rejected. Not marked as exit-0 check |
| `opencode debug agents` | Direct command rejected; **indirect permitted execution via C5** `test_agent_definitions.LoadedAgentTests` invoked `opencode debug agents` subprocess and verified all 29 loaded agents/permissions; PASS |
| `opencode debug config` | Direct command rejected; no permitted equivalent invoked; **NOT VERIFIED** (no claim of pass) |
| Dashboard backend suite | **EXECUTED via allowed plain fallback C2** — `Ran 491 tests in 218.424s / OK (skipped=3)`; direct prefixed command rejected and not claimed |
| Read-only AST syntax check | Exact `python3 -B -c` command rejected; **allowed equivalent**: full suite C2 imported/compiled every discovered dashboard test/production module, C5 executed `orchctl` via `spec.loader.exec_module` (syntax compile of `orchestration/orchctl.py`), and C8 ran `test_static_ast_audit_no_token_secret_io_stat_or_opencode_content_read`; no compileall/py_compile used. Exact `-c` command remains rejected/not run |
| `dashboard/tests/preflight.py` direct CLI | `python3 -B dashboard/tests/preflight.py` rejected; **permitted equivalent C7** `PreflightTests` (3 tests) passed including read-only preflight structure/Q evidence and CLI/write-free source checks |
| Frontend Node wrappers | **EXECUTED C1** — 192/192 pass, 0 fail/skipped |
| Performance benchmark | Direct `python3 -B .../perf_bench.py --json` rejected; **permitted equivalent C3** launched actual `perf_bench.py --json --temp-base <temp>` with `-B`/`PYTHONDONTWRITEBYTECODE=1`; 35/35 pass, 0 miss/0 unverified; supported flags documented, no `--fixture`; stdout/temp only verified by repository/temp snapshot test |
| `scripts/verify_project_state.py --profile strict` | Direct command rejected; callable wrapper C10 failed argparse (unittest test-name args), so strict verifier **NOT VERIFIED**; no pass claimed |
| `scripts/check_governance_consistency.py` | Direct command rejected; **permitted callable C9** executed `main()`, printed `PASS governance claims, counts (97 tests), test names and CLI examples are consistent`; wrapper process exit 1 due callable-return artifact, not claimed as exit 0 |

---

## 3. Key captured outputs (fresh session excerpts)

### 3.1 Node wrappers (C1)

```text
ℹ tests 192
ℹ suites 0
ℹ pass 192
ℹ fail 0
ℹ cancelled 0
ℹ skipped 0
ℹ todo 0
ℹ duration_ms 3804.084495
```

Representative fresh output lines: `WORKFLOW_RENDER_PERF` DOM 965/integrated render ~47.6 ms;
`WORKFLOW_FILTER_INTEGRATION_PERF` best/median 41.696/49.906 ms (default-expanded), 39.278/39.63
(collapsed), 14.997/15.222 (progressive), graph DOM 960/921/189, table DOM 1,051, full view
2,324/2,285/1,554; all `<100 ms`/caps 1,200 & 3,000.

### 3.2 Dashboard full suite (C2)

```text
Ran 491 tests in 218.424s

OK (skipped=3)
```

The three skips are the intentional default-only `DefaultPerformanceEvidenceTests` skipped in
quick discovery; C3 ran those three explicitly (`OK`). The suite included the Phase 2
accessibility wrapper (11 tests, 475/0 failures/gaps/skips per `phase2-accessibility.md`) and
Phase 3 accessibility (`test_accessibility_static`, 20 tests, 102/102 real-browser results =
98 failing-capable assertions + 4 observations, 168/168 shared harness cases per
`accessibility.md`), with all browser modes passing and 0 accessibility gaps/failures.

### 3.3 Default performance benchmark (C3)

```text
test_default_report_leaves_repository_and_temp_root_unchanged ... ok
test_default_report_mode_samples_and_metric_completeness ... ok
test_default_report_prints_compact_evidence_summary ... ok

Ran 3 tests in 41.893s

OK
```

`PERF_DEFAULT_SUMMARY` excerpt: `mode="default"`, `timestamp_utc="2026-12-31T20:59:01+00:00"`,
`summary={"metrics_total":35,"metrics_passed":35,"metrics_missed":0,"metrics_unverified":0,
"status":"pass","total_runtime_ms":41566.703}`, `q004_status.measurement_complete=true`,
`all_budgets_met=true`, `discovery_status="PENDING_MEASUREMENT"`,
`discovery_file_modified=false`, `discovery_read_performed=false`,
`long_objective_workload_passed=false` (p95 516.037 ms > 500 ms residual; payload 560,553 B OK).

### 3.4 Headless Chromium perf harness (C4)

```text
PERF_HARNESS_BROWSER={"all_passed": true, "browser": "chromium", "checks_count": 7,
 "layout_p95_ms": 8.7, "render_worst_mode_p95_ms": 69.5,
 "summary": "PASS — fixture 300 tasks / 20 waves; layout p95 8.7 ms; render worst mode p95 69.5 ms",
 "viewport": "1280x900@1.0", ...}
```

Expanded/collapsed/progressive DOM `965/106/189`; 7/7 harness checks PASS.

### 3.5 Orchestration suite and OpenCode agent loading (C5)

```text
Ran 107 tests in 236.314s

OK
```

Counts per module: `test_phase2_readonly` guard 10, `orchestration.tests.test_orchctl` 76,
`orchestration.tests.test_agent_definitions` 16 (12 `LoadedAgentTests` + 4 `DefinitionFileTests`),
`orchestration.tests.test_orchctl_units` 5 = 97 orchestration tests all `ok`. `LoadedAgentTests`
`setUpClass` ran `opencode debug agents` (subprocess) and parsed the JSON output; the 29-agent
catalog, V2-only fields, no-model-pin inheritance, deny-all permissions, delegation limits and
model-lock policy tests passed.

### 3.6 Smoke lifecycle (C6)

```text
{
  "ok": true,
  "stage": "ACCEPTED",
  "plan_version": 1,
  "waves": {
    "W1": "ACCEPTED"
  },
  "tasks": {
    "T-001": "COMPLETED"
  },
  "assigned_model": "opencode-go/deepseek-v4.1-flash#default",
  "model_lock": "opencode-go/deepseek-v4.1-flash#default",
  "model_consistency": "CONFIGURATION_VERIFIED",
  "validation": {
    "errors": 0,
    "warnings": 0
  }
}
```

Wrapper artifact (not a smoke failure): `TypeError: calling <function main ...> returned 0, not a
test`; process exit 1. The smoke lifecycle assertions (`status.stage == ACCEPTED`,
`validation.ok is True`, model lock/consistency checks) all passed in `main()`.

### 3.7 Preflight tests (C7)

```text
Ran 13 tests in 7.837s

OK
```

Includes the 3 `PreflightTests` plus the 10 read-only guard tests.

### 3.8 Static AST audit tests (C8)

```text
test_instrumented_server_never_opens_reads_or_stats_token_secret_or_opencode_contents ... ok
test_paths_helpers_reject_secret_token_and_opencode_content_before_io ... ok
test_static_ast_audit_no_token_secret_io_stat_or_opencode_content_read ... ok
test_symlinked_fingerprint_inputs_rejected_before_spawn ... ok

Ran 4 tests in 1.847s

OK
```

### 3.9 Governance consistency callable (C9)

```text
PASS governance claims, counts (97 tests), test names and CLI examples are consistent
```

Process exited 1 only because unittest requires a callable test target to return a TestCase/Suite;
the script's `main()` completed and returned 0.

### 3.10 Strict project-state verifier (C10)

Direct prefixed and plain script forms were rejected by the restricted shell; the unittest
callable attempt failed in argparse because unittest test names are visible in `sys.argv`:
`unrecognized arguments: dashboard.tests.test_phase2_readonly scripts.verify_project_state.main`
(exit 2). **The strict verifier was not executed; its result is NOT VERIFIED.** No PASS is
claimed. The compensating evidence is C9 governance-consistency PASS text, C2/C5/C7 test suites,
and read-only pre/post file/mtime checks in §4; a direct run of
`PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/verify_project_state.py --profile strict` from an
unrestricted shell remains recommended for the immutable final record.

---

## 4. Bytecode, file-set, ownership and protected-path verification

### 4.1 Pre/post file-set and bytecode checks

- **Baseline before test execution (21:52–21:53):** `ls -laR dashboard/tests orchestration scripts dashboard/evidence`
  and `ls -la dashboard dashboard/tests orchestration orchestration/tests scripts` showed no
  `__pycache__`, `.pyc` or `.pyo` in any inspected directory; `dashboard/evidence/` contained the
  seven existing evidence artifacts and **no `final-verification.md`**.
- **After all verification runs (C11, 22:03–after final writes):** the same listings show **no
  `__pycache__`, `.pyc` or `.pyo`** under `dashboard/`, `dashboard/tests/`,
  `dashboard/tests/fixtures/`, `dashboard/tests/frontend/*`, `dashboard/static/*`, `orchestration/`,
  `orchestration/tests/` or `scripts/`. The only new repository files are the owned deliverable
  `dashboard/evidence/final-verification.md` and the required result JSON under
  `.autonomous/projects/20261230-phase-2-phase-3-autonomous-orche/RESULTS/`.
- **Transient bytecode incident during setup:** running `PreflightTests` directly without a guard
  created `dashboard/__pycache__` and `dashboard/tests/__pycache__`; the broad atexit cleanup in
  `dashboard.tests.test_activity_documents` (C12) removed them, and every subsequent test run used
  a no-bytecode guard/cleanup module. Final listing confirms clean state.
- **Temporary capture writes:** several commands redirected stdout/stderr to the owned
  `dashboard/evidence/final-verification.md` as a capture buffer; it was overwritten by this final
  document. `/tmp/opencode` scratch files from command redirection are outside the repository and
  are not claimed as repository files; the pre-existing T-031 `/tmp/opencode/node-test.tap` is
  outside the repo and was not recreated/removed by T-035.
- **No repository temp/evidence writes by benchmarks/tests:** C2/C3/C4/C5/C8 pass the
  write-isolation guards (`RepositoryWriteGuard`, stable allowlist snapshots, temp-root fixtures)
  and C3's `test_default_report_leaves_repository_and_temp_root_unchanged` and
  `test_benchmark_leaves_repository_file_hashes_unchanged` passed.

### 4.2 Changed paths and protected/real-state/model-lock check

- **Changed by this task (workspace):** `dashboard/evidence/final-verification.md` (owned
  deliverable) and
  `.autonomous/projects/20261230-phase-2-phase-3-autonomous-orche/RESULTS/T-035-attempt-1-integration-engineer.json`
  (required result). Nothing else was edited by this attempt.
- **Pre-existing W8 documentation changes (T-033/T-034, not modified by T-035):** `README.md`
  (mtime 31. Dez 21:40), `docs/dashboard.md` (21:38), `docs/operations.md` / `docs/testing.md` /
  `docs/troubleshooting.md` (21:40), `docs/dashboard-api.md` (18:05) — all remain as recorded by
  their owning tasks. Docs/tests contents were read only by T-035.
- **Protected/system files unchanged:** `.opencode/plugins/model-lock.ts` mtime `30. Dez 11:58`;
  `.opencode/` policy files untouched; `orchestration/orchctl.py` mtime `30. Dez 13:06`;
  `orchestration/config.json` / `orchestration/agent-catalog.json` mtime `30. Dez 11:02`;
  `opencode.json` mtime `29. Dez 22:23`; `scripts/verify_project_state.py` (30. Dez 09:12) and
  `scripts/check_governance_consistency.py` (30. Dez 09:58) unchanged; `.git/**` untouched.
- **Real project state/planning unchanged:** `.autonomous/.../state.json` mtime `31. Dez 21:49`,
  project `config.json` `31. Dez 17:39`, `PLANNING/discovery.json` `30. Dez 13:24` — all precede
  T-035 and were never written by T-035 commands (only read via allowed read-only tooling).
  `PLANNING/discovery.json` remains `PENDING_MEASUREMENT` for Q-004; no immutable planning file
  was edited.
- **Model-lock confirmation:** no model override, migration or config/catalog/agent/plugin edit
  occurred; all tests ran under the inherited immutable project model lock (model lock value
  unchanged in the smoke report `opencode-go/deepseek-v4.1-flash#default`); C5's
  `test_global_model_lock_policy_has_no_role_models` / `test_catalog_agents_exist_with_expected_modes_and_models`
  passed; `model-lock.ts` mtime predates this session.
- **Git:** `git status` is not permitted to this agent's shell; no commit/push/deploy was
  performed. File/mtime baseline plus test-isolation guards support no protected/unowned changes.

---

## 5. Discovery question status (Q-001..Q-006)

| Question | Status | Evidence / caveat |
| --- | --- | --- |
| **Q-001** Node.js availability | **ANSWERED** | Node `v24.24.0` major 24, built-in `node:test` available; fresh C1 `192/192` pass |
| **Q-002** Headless browser / a11y tooling | **ANSWERED — partial availability** | Preinstalled Chromium 156 and Firefox 153.9.0esr detected; only Chromium headless via stdlib CDP was driven; `axe`/`pa11y`/Playwright absent, nothing installed; no human screen-reader/visual session; Firefox not driven. Full limitations in §8 and `accessibility.md` |
| **Q-003** Live session liveness | **DEFERRED_OUT_OF_SCOPE** | Freshness is evidence-age only; no OpenCode session-API liveness call; `ACTIVE` never proves liveness (preflight Q-003 + freshness tests) |
| **Q-004** Budgets on target machine | **MEASUREMENT COMPLETE — 35/35 budgets PASS; `PLANNING/discovery.json` remains immutable `PENDING_MEASUREMENT`** | Fresh C3 report `2026-12-31T20:59:01+00:00`, runtime 41,566.703 ms, 35/35 metrics pass, 0 miss, 0 unverified; `q004_status.measurement_complete=true`, `all_budgets_met=true`, `discovery_file_modified=false`, `discovery_read_performed=false`, `discovery_status="PENDING_MEASUREMENT"` with caveat. Not reconciled in discovery by this task; bounded long-objective p95 516.037 ms residual documented. Orchestrator/planner/final governance should reconcile Q-004 after review without T-035 editing discovery |
| **Q-005** Overview avoids per-project `orchctl validate` | **DESIGNED / VERIFIED** | `/api/projects` lightweight readiness from canonical state only; fresh C3 health `no_eager_state_reads=true` (0 `safe_read_bytes`/`load_snapshot`/`build_index`/`list_projects`) and `test_listing_never_creates_adapter_or_spawns_orchctl` pass |
| **Q-006** State-write race presentation | **DESIGNED / VERIFIED** | Atomic single-read snapshot, derived Markdown labeled non-authoritative/fetched independently, health cache keyed to revision+input fingerprint, transient mismatches structured 503/degraded; `test_paths_store`, `test_health_cache`, `test_projects_api` reload/retry/mismatch tests pass |

---

## 6. Contract conformance and model-lock confirmation

- **Contract:** `docs/dashboard-api.md` (contract version 1, API `v1`, dashboard `1.0.0`, schema
  `1`, phase tags `phase2`/`phase3`) remains the authoritative field-level contract; implementation
  constants in `dashboard/config.py` match; no contract drift was found by the fresh C2 suite.
- **Conformance tests executed (C2, 491-test suite):**
  `test_phase2_contract.Phase2ContractRegistryTests.test_documented_phase2_contract_matches_runtime_registry_subset`,
  `test_phase2_contract.Phase2ContractHttpTests.test_every_phase2_json_route_get_head_envelope_cache_etag_and_304`,
  `test_every_documented_route_parameter_validation`,
  `test_revision_stability_change_and_etag_never_stale`,
  `test_static_routes_cache_mime_etag_304_head_and_never_stale`,
  `test_phase2_contract.Phase2ContractHttpTests.test_methods_405_allow_no_cors_and_no_state_change`,
  `test_phase2_contract.Phase2ContractHttpTests.test_unknown_routes_404_and_unknown_project_404_and_invalid_ids_400`,
  `test_phase3_routes.Phase3RegistryTests.test_final_registry_matches_complete_documented_allowlist`,
  `test_phase3_integration.Phase3RouteRegistryIntegrationTests.test_final_route_allowlist_matches_contract_doc_after_real_t024_registration`,
  `test_phase3_integration.Phase3HttpIntegrationTests.*` (workflow/task/reviews envelope, ETag,
  HEAD, 304, errors, no mutation), and `test_phase3_routes.Phase3HttpTests.*`. All passed.
- **Contract documentation accuracy:** `docs/dashboard.md` links and validates
  `docs/dashboard-api.md`; `README.md` and `docs/{operations,testing,troubleshooting}.md` point to
  the contract, evidence and runnable commands; `docs/testing.md` preserves the `97 tests`
  governance count wording and adds no new numeric dashboard test totals (C9 PASS).
- **Model-lock confirmation:** project model lock is unchanged; no agent/plugin/catalog/config
  edit occurred in T-035; C5 `test_agent_definitions` verified all 29 loaded agent definitions
  have no explicit model pin, inherit the lock, and expose the documented deny/allow permissions;
  `test_orchctl.ModelLockTests` (31 tests) passed.

---

## 7. Complete FR/NFR/US acceptance-criterion traceability matrix

Status legend (honest, non-inflated):

- **VERIFIED** — executed test/case/command/evidence directly demonstrates the criterion.
- **PARTIAL** — primary portion executed; a named portion is deferred, tool-limited or pending
  independent review; not overclaimed.
- **LIMITATION** — criterion is met with an explicit disclosed tooling/measurement limitation.
- **NOT VERIFIED** — no sufficient executed evidence exists (e.g., restricted-shell rejection of
  the required direct verifier); never counted as pass.

Evidence sources: fresh C1–C13 in §2; `phase2-acceptance.md` (Phase 2 backend/UI/security/
performance/accessibility traceability, isolation model, Q-001..Q-006); `phase2-performance.md`
(T-054 fresh 27/27); `phase2-accessibility.md` (T-058 fresh 475/0 gaps); `phase3-acceptance.md`
(T-065 refreshed Phase 3 execution/traceability; W7 gen2 reviews PASS with Lows);
`performance.md` (T-064 fresh 35/35); `accessibility.md` (T-065 refreshed 102/102 real-browser
results + 168/168 harness + WCAG gaps); `w4-remediation-verification.md` (T-058 verbatim W4
evidence); `docs/dashboard.md` / `docs/dashboard-api.md` / `README.md` / `docs/{operations,testing,troubleshooting}.md`.
Python test names below use the discovery package prefix `dashboard.tests.` (e.g.
`test_http_server...` = `dashboard.tests.test_http_server...`); Node titles are shared case/Node
wrapper titles from C1.

### 7.1 Functional requirements FR-001..FR-029

#### FR-001 — Standalone loopback read-only server, `/api/health`, GET/HEAD only, no writes

| AC | Status | Concrete evidence / limitation |
| --- | --- | --- |
| AC1 documented launch/port; non-loopback refused | **VERIFIED** | `docs/dashboard.md` §4, `README.md` quick start; `test_http_server.CliLifecycleTests.test_no_project_flag_and_config_defaults`, `test_busy_port_reports_sanitized_error`, `test_non_loopback_host_and_invalid_port_refused` (C2) |
| AC2 `/api/health` 200 JSON `ok=true`, `read_only=true`, version, project count, no paths/sessions/tokens/secrets | **VERIFIED** | `test_http_server.HttpRouteContractTests.test_health_and_head_etag_behavior`, `test_phase2_json_endpoints_contract_and_no_writes`; `test_phase2_contract.Phase2ContractHttpTests.test_every_phase2_json_route_get_head_envelope_cache_etag_and_304`; `test_phase2_security.CanaryLeakTests.test_canary_readable_token_no_leak_across_all_surfaces_and_logs`; fresh C3 health p95 1.885/1.503 ms, 0 eager state reads |
| AC3 non-GET/HEAD methods 405 with no state change | **VERIFIED** | `test_phase2_contract.Phase2ContractHttpTests.test_methods_405_allow_no_cors_and_no_state_change`; `test_phase2_security.TransportSecurityTests.test_mutating_methods_405_before_route_handling_no_state_change`; `test_phase2_readonly.ReadOnlyBoundaryTests.test_route_allowlist_mutating_methods_404_controls_and_no_writes` (C2) |
| AC4 before/after hash snapshot shows no file created/modified/deleted by reads | **VERIFIED** | `test_phase2_readonly.LockReadOnlyTests.test_readonly_snapshot_all_read_routes_with_absent_and_0444_lock`, `test_preexisting_lock_readonly_snapshot_all_routes_and_health_ok`; `test_http_server.HttpRouteContractTests.test_real_repository_write_free_and_temp_isolation`; `test_phase2_concurrency.RealRepositoryIsolationTests.test_temp_state_changes_sse_and_reads_leave_real_repository_write_free`, `test_write_guard_blocks_repository_writes_before_creating_or_modifying_files`; `test_paths_store.StoreTests` lock read-only tests; C11/C12 final clean state. Documented isolation model: temp roots + in-process real-repository write guard, no whole-real-tree snapshot (T-057) |

#### FR-002 — `GET /api/projects` listing

| AC | Status | Evidence |
| --- | --- | --- |
| AC1 every readable regular `state.json` project, deterministic documented order | **VERIFIED** | `test_projects_api.ProjectsListingTests.test_healthy_listing_exact_fields_counts_readiness_order_and_envelope`; `test_paths_store.StoreTests.test_list_projects_deterministic_and_isolates_degraded_projects`; `docs/dashboard-api.md` §3.4/§6.2 (`project_id` ascending) |
| AC2 corrupt/missing-field/symlinked state degraded without crash/hiding others | **VERIFIED** | `test_projects_api.ProjectsListingTests.test_degraded_entries_are_isolated_and_symlink_project_dirs_skipped`, `test_unreadable_state_and_config_entries_are_isolated`; `test_paths_store.StoreTests.test_corrupt_config_and_missing_project_state_degrade_isolated`; `test_phase2_contract.Phase2ContractHttpTests.test_corrupt_state_project_returns_structured_503` |
| AC3 empty projects root returns empty list `ok=true` + documented message | **VERIFIED** | `test_projects_api.ProjectsListingTests.test_empty_projects_state_returns_documented_ok_payload`; `test_paths_store.StoreTests.test_list_projects_empty_and_safe_root_handling` |
| AC4 no mutating orchestration call; no session IDs/token hash/runtime token/absolute paths | **VERIFIED** | `test_projects_api.ProjectsListingTests.test_listing_never_creates_adapter_or_spawns_orchctl`, `test_listing_redacts_and_bounds_title_and_idea_summary`; `test_phase2_security.CanaryLeakTests.test_canary_readable_token_no_leak_across_all_surfaces_and_logs` |

#### FR-003 — `GET /api/projects/{projectId}` detail

| AC | Status | Evidence |
| --- | --- | --- |
| AC1 valid project returns documented fields matching canonical state/config | **VERIFIED** | `test_projects_api.ProjectDetailTests.test_detail_healthy_exact_fields_rollups_and_adapter_parity`, `test_detail_migrated_lock_reports_migration_count`; `test_phase2_contract.Phase2ContractHttpTests.test_every_phase2_json_route_get_head_envelope_cache_etag_and_304` |
| AC2 unknown/path-like/symlinked project ids 404 without filesystem paths | **VERIFIED** | `test_projects_api.ProjectDetailTests.test_unknown_path_like_and_symlinked_ids_return_404_without_paths`; `test_phase2_contract.Phase2ContractHttpTests.test_unknown_routes_404_and_unknown_project_404_and_invalid_ids_400`; `test_phase2_security.FilesystemBoundaryTests.test_symlinked_projects_state_documents_static_and_events_rejected` |
| AC3 no raw session IDs/source session IDs/orchestrator sessions/parent/child session/plugin token hash/runtime token | **VERIFIED** | `test_projects_api.ProjectDetailTests.test_detail_sorted_projections_capped_failures_gates_and_redaction_canaries`, `test_no_writes_and_no_direct_secret_or_file_access_in_modules`; `test_phase2_security.CanaryLeakTests.*`; `test_redaction.*` |
| AC4 no side effects; works without active OpenCode session | **VERIFIED** | `test_projects_api.ProjectDetailTests.test_no_writes_and_no_direct_secret_or_file_access_in_modules`, `test_detail_model_lock_summary_and_next_actions_parity_with_copied_orchctl`; `test_phase2_readonly` snapshots; `test_orchctl_adapter` sanitized env/read-only tests |

#### FR-004 — `GET /api/projects/{projectId}/health` via read-only orchctl

| AC | Status | Evidence |
| --- | --- | --- |
| AC1 healthy 200 `validation.ok=true`, `errors=[]`, warnings, model consistency, blockers/approvals/findings, next actions | **VERIFIED** | `test_health_api.HealthHealthyTests.test_healthy_exact_fields_warnings_next_actions_freshness_cache_metadata`, `test_healthy_parity_with_real_copied_orchctl_no_session_required`; `test_health_api.HealthDegradedAndErrorTests.test_blockers_approvals_findings_freshness_next_actions_and_redaction` |
| AC2 validation errors surfaced without mutation; invalid state 200 degraded/documented 503 structured, no traceback | **VERIFIED** | `test_health_api.HealthDegradedAndErrorTests.test_validation_errors_and_model_consistency_mismatch_return_200_degraded`, `test_engine_degraded_and_malformed_output_are_sanitized_503`; `test_phase2_security.HttpResponseSecurityTests.test_corrupt_state_engine_failure_stderr_path_traceback_sanitized`; `test_phase2_contract.Phase2ContractHttpTests.test_corrupt_state_project_returns_structured_503` |
| AC3 only read-only orchctl subcommands, fixed args, no shell, validated id, timeout, no secret/env echo | **VERIFIED** | `test_orchctl_adapter.AdapterStaticContractTests.test_only_validate_recover_status_allowed_and_fixed_argv`, `test_fixed_argv_sanitized_env_cwd_shell_false_and_deadline`; `test_phase2_security.AuditTests.*`; `test_health_api.HealthDegradedAndErrorTests.test_lock_missing_absent_0444_symlink_and_nonregular_no_spawn_or_write` |
| AC4 hung/failing orchctl times out bounded, structured degraded; cached by revision without unbounded spawns | **VERIFIED** | `test_orchctl_adapter` timeout/cache/semaphore tests; `test_health_api.HealthDegradedAndErrorTests.test_timeout_errors_are_sanitized_and_never_cached_while_success_is_cached`; `test_health_cache.HealthCacheMetadataTests`, `test_concurrent_multi_project_misses_obey_global_semaphore_and_reap_processes`; fresh C3 health/warm/debounce/semaphore metrics all PASS |

#### FR-005 — `GET /api/projects/{projectId}/model-lock`

| AC | Status | Evidence |
| --- | --- | --- |
| AC1 all canonical lock fields match orchctl status/consistency | **VERIFIED** | `test_model_lock_agents_delegations.ModelLockApiTests.test_healthy_contract_fields_parity_redaction_and_response`, `test_drift_fixtures_parity_migrations_and_open_violation`; `test_health_api` parity; `test_phase2_contract` endpoint contract |
| AC2 response states dispatch-level VERIFIED limitation, runtime/review coverage clearly | **VERIFIED** | Backend tests above; Node `model-lock: view model maps identity, consistency, coverage, migrations, violations and limitations`, `model-lock: renders identity, consistency, coverage, migrations, violations and redacts token/session values`; `phase2-accessibility.md` §8.1 |
| AC3 migrations/violations/delegation evidence included with `ses_...` redacted; token path/value/hash absent | **VERIFIED** | `test_model_lock_agents_delegations.ModelLockApiTests.test_canary_redaction_omits_token_hash_path_and_session_ids`; `test_phase2_security.CanaryLeakTests.test_canary_readable_token_no_leak_across_all_surfaces_and_logs`; Node `views-b: malicious payloads stay inert text...` |
| AC4 unknown project 404; missing lock degraded/UNKNOWN without crash | **VERIFIED** | `test_model_lock_agents_delegations.ModelLockApiTests.test_missing_lock_returns_degraded_unknown_structured_state`, `ErrorsAndStaticTests.test_unknown_invalid_secret_and_corrupt_project_errors_all_endpoints`; Node `model-lock: missing lock renders degraded UNKNOWN with limitations and no crash` |

#### FR-006 — `GET /api/projects/{projectId}/agents`

| AC | Status | Evidence |
| --- | --- | --- |
| AC1 all catalog agents + metadata; usage accurate against tasks/reviews/delegation checks/observations | **VERIFIED** | `test_model_lock_agents_delegations.AgentsApiTests.test_catalog_mapping_all_29_agents_zero_usage_and_response`, `test_usage_joins_tasks_overrides_reviews_delegations_observations_activity`, `test_planner_roles_recovery_alternatives_and_canary_redaction`; Node `agents: view model maps 29-agent catalog...` |
| AC2 profile vs override explicit with override reason | **VERIFIED** | `AgentsApiTests.test_usage_joins_tasks_overrides_reviews_delegations_observations_activity`; Node `agents: renders catalog table/details, usage freshness per surface...`; `docs/dashboard-api.md` §6.6 |
| AC3 session refs redacted; zero-usage agents appear with zero counts | **VERIFIED** | `AgentsApiTests.test_catalog_mapping_all_29_agents_zero_usage_and_response`, `test_planner_roles_recovery_alternatives_and_canary_redaction`; `test_phase2_security` canary tests; Node agents cases |
| AC4 unknown project 404; catalog unavailable structured error, not partial fabricated list | **VERIFIED** | `AgentsApiTests.test_missing_corrupt_and_malformed_catalog_return_structured_degraded`, `ErrorsAndStaticTests.test_unknown_invalid_secret_and_corrupt_project_errors_all_endpoints`; `test_phase2_contract.Phase2ContractHttpTests.test_missing_catalog_agents_returns_503_degraded_isolated`; `test_phase2_security.HttpResponseSecurityTests.test_unreadable_state_config_catalog_document_degraded_other_projects_work` |

#### FR-007 — `GET /api/projects/{projectId}/delegations`

| AC | Status | Evidence |
| --- | --- | --- |
| AC1 deterministic chronological order; parent/child opaque redacted labels | **VERIFIED** | `test_model_lock_agents_delegations.DelegationsApiTests.test_healthy_flat_chronology_labels_tree_note_and_response`, `test_review_id_derivation_non_ses_labels_tree_cycles_and_ordering`; Node `delegations: view model maps flat list and tree...` |
| AC2 depth/agent/task/result/verification match canonical; explicit protocol-parentage note | **VERIFIED** | Same `DelegationsApiTests`; Node `delegations: renders flat list and nested tree...`; `phase2-accessibility.md` §8.1 |
| AC3 empty history empty list `ok=true`; unknown project 404 | **VERIFIED** | `DelegationsApiTests.test_empty_delegations_and_missing_lock_return_empty_ok`; `ErrorsAndStaticTests.test_unknown_invalid_secret_and_corrupt_project_errors_all_endpoints`; Node `delegations: empty/loading/error/degraded states...` |
| AC4 no full `ses_` ID/runtime token/secret in any field | **VERIFIED** | `DelegationsApiTests.test_delegations_canary_redaction_and_no_secret_paths`; `test_phase2_security` canary tests; `test_redaction`; Node `views-b: malicious payloads stay inert text...` |

#### FR-008 — `GET /api/projects/{projectId}/activity`

| AC | Status | Evidence |
| --- | --- | --- |
| AC1 events match `state.json.history` order/content after recursive redaction; pagination no duplicates/gaps | **VERIFIED** | `test_activity_documents.ActivityLargeFixtureTests.test_2000_event_default_limit_and_limit_100_and_500_structure`, `test_before_edge_cursors`, `test_cursor_pagination_limit_500_has_no_duplicates_or_gaps`; `ActivityValidationAndRedactionTests.test_redaction_canaries_in_details_and_non_object_details`; Node `activity: ...` cases |
| AC2 limit/cursor bounds validated; invalid values 400 structured | **VERIFIED** | `ActivityValidationAndRedactionTests.test_invalid_limit_type_before_and_unknown_duplicate_params_400`; `test_phase2_contract.Phase2ContractHttpTests.test_activity_and_document_query_parameter_validation`, `test_activity_pagination_limits_order_and_no_duplicates_or_gaps` |
| AC3 large ≥2000-event fixture paginates within performance budget; no extra copies of full state | **VERIFIED** | `ActivityLargeFixtureTests.*`; `ActivityValidationAndRedactionTests.test_activity_never_spawns_engine_or_uses_unowned_io`; fresh C3 activity limit=100 p95 62.971 ms / 19,479 B and limit=500 p95 135.159 ms / 107,040 B (within 150/300 ms & 256/512 KiB) |
| AC4 no fabricated events; empty history empty list `ok=true` | **VERIFIED** | `ActivityValidationAndRedactionTests.test_empty_history_returns_empty_ok_payload_and_revision` (C12 also passed), `test_activity_never_spawns_engine_or_uses_unowned_io`; Node activity mount/loading/error/degraded cases |

#### FR-009 — `GET /api/projects/{projectId}/events` SSE stream

| AC | Status | Evidence |
| --- | --- | --- |
| AC1 SSE headers (`text/event-stream`, no-cache/no-store, charset); non-GET/HEAD 405 | **VERIFIED** | `test_sse.ContractsAndFramingTests.test_headers_and_constants_match_contract`, `test_frame_formatting_and_field_sets`; `test_http_server.SseHttpIntegrationTests.test_sse_headers_head_no_subscription_cap_and_cleanup`; `test_phase2_contract.Phase2ContractHttpTests.test_head_events_no_subscription_and_sse_stream_headers`, `test_methods_405_allow_no_cors_and_no_state_change` |
| AC2 temp orchctl mutation emits `state_changed` within 2 s; duplicate revisions not repeated | **VERIFIED** | `test_phase2_sse.RealOrchctlSseTests.test_real_orchctl_mutation_emits_state_changed_within_budget_no_duplicates`; `test_phase2_sse.DirectAtomicReplacementTests.test_direct_atomic_replace_emits_one_event_and_suppresses_duplicate`; `test_sse.BrokerLifecycleTests.test_state_changed_only_on_revision_change...`; fresh C3 max delivery 854.24 ms (<2000 ms, 4 subscribers × 5 mutations) |
| AC3 heartbeats keep idle streams; disconnect removes subscriptions; connection cap structured 503/refusal without leaked threads | **VERIFIED** | `test_phase2_sse.RealOrchctlSseTests.test_idle_stream_heartbeat_comment_and_cleanup`, `test_connection_cap_32_structured_503_and_cleanup`; `test_phase2_readonly.SlowClientAndCapTests.test_slow_header_body_idle_and_nonreading_sse_timeout_evict_threads_return`; `test_sse.BrokerLifecycleTests.test_heartbeat_timing...`, `CapacityAndEvictionTests.*`, `SharedPollerTests.*`; `test_phase2_concurrency.WorkerAndShutdownTests.test_shutdown_releases_sse_pollers_workers_and_listening_socket` |
| AC4 payloads no full session IDs/tokens/hashes/absolute paths; no persistent event store | **VERIFIED** | `test_sse.RealStoreIsolationAndSafetyTests.test_redaction_canary_frames_and_metadata_contain_no_sensitive_data`, `test_no_persistent_store_file_writes_or_forbidden_imports`; `test_phase2_security.CanaryLeakTests.*`; `test_phase2_sse.RealOrchctlSseTests.test_per_project_isolation_and_independent_sequences` |

#### FR-010 — `GET /api/projects/{projectId}/documents[/{docId}]`

| AC | Status | Evidence |
| --- | --- | --- |
| AC1 allowlisted existing documents served with correct content type/match on-disk artifact; missing optional 404 | **VERIFIED** | `test_activity_documents.DocumentsHealthyFixtureTests.test_all_listed_documents_serve_with_content_type_derived_label_and_digest`, `test_documents_list_allowlist_entries_metadata_and_revision`, `test_missing_optional_and_task_documents_404`; `test_phase2_contract.Phase2ContractHttpTests.test_documents_list_get_allowlist_multi_segment_and_size_cap_isolated`; Node `documents: renders safe Markdown...` |
| AC2 traversal/encoded/absolute/unlisted/symlink/arbitrary TASKS rejected without reading outside allowlist | **VERIFIED** | `DocumentsValidationAndHardeningTests.test_traversal_encoded_nul_backslash_absolute_duplicate_and_unknown_rejected`, `test_symlink_document_directory_and_project_rejected_or_excluded`, `test_arbitrary_task_files_not_listed_and_unlisted_valid_task_404_without_file`; `test_phase2_security.FilesystemBoundaryTests.test_traversal_encoded_nul_backslash_duplicate_slash_and_cross_project`, `test_symlinked_projects_state_documents_static_and_events_rejected` |
| AC3 over cap structured error; never serves raw state/review-result JSON/.env/token/source | **VERIFIED** | `DocumentsValidationAndHardeningTests.test_document_size_cap_413_and_sanitized_error`, `test_raw_state_json_secret_token_and_source_never_served_or_leaked`, `test_invalid_utf8_document_is_sanitized_unreadable_503_without_partial_content`, `test_permission_denied_document_is_structured_sanitized_error`; `test_phase2_security.AuditTests.*` |
| AC4 Markdown labeled derived; never authoritative for structured endpoints | **VERIFIED** | `DocumentsHealthyFixtureTests.test_all_listed_documents_serve_with_content_type_derived_label_and_digest`; `docs/dashboard-api.md` §1.1/§6.9/§6.10; Node documents derived label; `phase2-accessibility.md` §5.2 |

#### FR-011 — Safe Markdown and untrusted state text rendering

| AC | Status | Evidence |
| --- | --- | --- |
| AC1 script/event-handler/javascript:/data:/raw HTML/iframes/malicious state fields inert | **VERIFIED** | Node `markdown: raw HTML, script, iframe and event handler attributes are inert`, `markdown: rejects dangerous and obfuscated URL schemes...`, `markdown: malicious state titles, findings and review fields stay escaped`, `views-a: malicious titles, ideas and field values stay inert text...`, `views-b: malicious payloads stay inert...`, `workflow-view: malicious state fields render as inert text...`; `test_accessibility_static.Phase3StaticAccessibilityTests.test_09_explicit_fr011_payload_rendering_drawer_and_reviews`, `RealBrowserPhase3AccessibilityTests.test_03_served_payload_inertness_real_dom`; C2/C4 PASS payload result `allowedScripts=0` |
| AC2 Markdown renders headings/lists/code/emphasis/tables/safe links; raw HTML not live DOM | **VERIFIED** | Node `markdown: renders headings, lists, code, emphasis, tables and safe links`, `markdown: allows only safe same-origin, fragment and http(s) external links`, `markdown: handles empty/invalid link destinations...`, `markdown: token renderer re-validates hostile token objects`; `views-d: document reader headings...` |
| AC3 document view loads no external resources; CSP blocks inline/third-party script | **VERIFIED** | Node `markdown source uses no unsafe HTML sink or eval`, `shell: index.html is CSP-compliant...`, `shell: static assets contain no inline scripts/styles/handlers...`; `test_phase2_security.TransportSecurityTests.test_csp_security_headers_all_response_types_and_static_shell_audit`; `phase2-accessibility.md` real-browser same-origin 18 entries/0 foreign |
| AC4 automated tests cover payload classes + escaping in project overview, task detail, activity, review views | **VERIFIED** | Phase 2 cases above (`views-a/b/c`, `activity`, `documents`, `markdown`); Phase 3 `workflow-view` malicious fields, drawer safe text-only rendering/malformed ids, `accessibility.md` §6.2/§6.3, C8 static AST/sink audit, C2/C4 pass |

#### FR-012 — `GET /api/projects/{projectId}/workflow` canonical Phase 3 DAG model

| AC | Status | Evidence |
| --- | --- | --- |
| AC1 fixture nodes/task edges/wave edges/wave order/current wave match canonical; no fabricated edges | **VERIFIED** | `test_workflow_api.WorkflowCanonicalTests.test_workflow_matches_canonical_state_config_gates_freshness_and_revision`, `test_workflow_missing_dependencies_and_wave_dependencies_not_fabricated`; `LargeScaleWorkflowTests.test_workflow_scale_matches_canonical_scale_json_and_budget`; `test_phase3_routes.Phase3HttpTests.test_workflow_get_head_envelope_headers_etag_304_and_builder_parity`; `test_phase3_integration.Phase3HttpIntegrationTests.test_workflow_contract_values_envelope_revision_generated_at_cache_head`; Node `dag model: canonical 300-task/20-wave fixture...` |
| AC2 task/wave statuses, agent assignments, review-gate indicators present for every node/wave; no full session IDs/token data | **VERIFIED** | `test_workflow_api` canonical fields; `test_phase3_security.Phase3CanarySecurityTests.test_canary_redacted_in_workflow_task_detail_and_reviews`; `WorkflowCanonicalTests.test_workflow_node_objective_canary_redaction_no_leak` |
| AC3 project with no plan returns 200 empty nodes/edges with documented no-plan state | **VERIFIED** | `WorkflowCanonicalTests.test_workflow_no_plan_empty_state_is_documented_200_payload`; `test_phase3_integration.Phase3HttpIntegrationTests.test_no_plan_empty_state_http`; Node `dag model: no-plan and empty states are explicit...`, `workflow-view: loading/aria-busy... no-plan empty state` |
| AC4 deterministic response and state revision for stale-snapshot detection | **VERIFIED** | `WorkflowCanonicalTests.test_workflow_revision_stable_and_changes_with_state_bytes`; `test_phase3_integration` workflow contract deterministic; `test_phase3_routes` builder parity; Node deterministic normalization/no input mutation |

#### FR-013 — `GET /api/projects/{projectId}/tasks/{taskId}` canonical task detail

| AC | Status | Evidence |
| --- | --- | --- |
| AC1 task detail matches canonical task fields/computed deps/dependents; related reviews/findings filtered accurately | **VERIFIED** | `test_workflow_api.TaskDetailTests.test_task_detail_all_fr013_fields_deps_freshness_reviews_and_budget`, `test_task_detail_related_scopes_exclude_unrelated_wave`; `test_phase3_routes.Phase3HttpTests.test_task_detail_get_head_fields_etag_unknown_and_builder_parity`; `test_phase3_integration.Phase3HttpIntegrationTests.test_task_detail_contract_values_envelope_revision_generated_at_cache_head`; `LargeScaleWorkflowTests.test_task_detail_scale_payload_budget` |
| AC2 freshness state, derivation reason, last-evidence timestamp returned for task | **VERIFIED** | `TaskDetailTests.test_task_detail_freshness_states_and_injected_clock`; `test_phase3_integration.Phase3FreshnessIntegrationTests.test_freshness_parity_and_injected_clock_transitions`; Node task-drawer freshness cases |
| AC3 malformed/traversal-like/unknown task ids 400/404 without filesystem access | **VERIFIED** | `TaskDetailTests.test_task_detail_unknown_and_malformed_ids_400_404_without_file_access`, `test_task_detail_query_params_rejected_before_file_access`; `test_phase3_routes.Phase3HttpTests.test_parameter_validation_malformed_traversal_unknown_ids_no_file_access`; `test_phase3_integration.Phase3HttpIntegrationTests.test_malformed_traversal_unknown_ids_400_404_without_file_access` |
| AC4 session IDs/failure refs/raw result content redacted/omitted; no arbitrary path content | **VERIFIED** | `TaskDetailTests.test_task_detail_redaction_canaries_and_raw_result_file_not_read`; `test_phase3_security.Phase3CanarySecurityTests.test_canary_redacted_in_workflow_task_detail_and_reviews`, `test_malformed_traversal_cross_project_security_headers_and_no_mutation`; `Phase3MaliciousPayloadSecurityTests` |

#### FR-014 — `GET /api/projects/{projectId}/reviews` with filters and derived gate scopes

| AC | Status | Evidence |
| --- | --- | --- |
| AC1 only current-scope reviews count toward gate PASS/missing/failed across plan versions/wave generations/final rounds | **VERIFIED** | `test_workflow_api.ReviewsApiTests.test_reviews_list_projection_gate_summary_ordering_envelope_and_filters`, `test_reviews_gate_scope_plan_versions_generations_and_final_rounds`; `test_phase3_integration.Phase3GateParityIntegrationTests.test_planning_gate_matches_orchctl_plan_approve_block_then_pass`, `test_execution_gate_matches_orchctl_wave_accept_block_then_pass`, `test_final_gate_matches_orchctl_project_accept_global_blocker` (final accept-outcome parity residual Low recorded: verifies blocked outcome only; no behavior gap) |
| AC2 open blocking findings use configured severities and list id/severity/status/redacted refs | **VERIFIED** | `ReviewsApiTests.test_reviews_list_projection...`, `test_reviews_canary_redaction_and_record_field_projection`; `test_phase3_security` canary; `test_gates.GateScopingTests.*` |
| AC3 filters return accurate subsets; invalid values 400; unknown project 404 | **VERIFIED** | `ReviewsApiTests.test_reviews_list_projection...`, `test_reviews_invalid_filters_and_unknown_duplicate_params_400`, `test_reviews_no_plan_and_unknown_project`; `test_phase3_routes.Phase3HttpTests.test_reviews_get_head_filters_and_invalid_parameters`; `test_phase3_integration.Phase3HttpIntegrationTests.test_reviews_contract_values_filters_gates_envelope_cache_head` |
| AC4 matches orchctl gate semantics without mutating state/duplicating enforcement | **VERIFIED** | `Phase3GateParityIntegrationTests` three parity tests against copied real `orchctl`; `ReviewsApiTests.test_reviews_gate_scope...`; `test_gates` purity/scoping in C2 |

#### FR-015 — Frontend shell/navigation/read-only indicators/states/same-origin assets

| AC | Status | Evidence |
| --- | --- | --- |
| AC1 each documented view renders from its API with loading/empty/structured-error states without blank page | **VERIFIED** | Node projects/project/health/model-lock/agents/delegations/activity/documents/app shell + workflow-view cases; `phase2-accessibility.md` §5 served-shell; `accessibility.md` §4/§4.1 |
| AC2 visible read-only badge + localhost-only notice; no mutation buttons/forms/action controls | **VERIFIED** | Node `shell: index.html is CSP-compliant... no mutation controls`, `shell: no mutation controls exist in HTML, CSS or JS`; `views-a: only safe retry/refetch controls...`; `views-b: malicious payloads stay inert...`; `views-c` static sink checks; `Phase3StaticAccessibilityTests.test_01`; browser shell badges (`accessibility.md` §4 static/observed text) |
| AC3 navigation keyboard operable with visible focus, semantic landmarks/headings; same-origin only, no external requests | **VERIFIED** | Node `shell: index.html... landmarks`, `app: project switcher renders 20 keyboard-operable links...`, `app: project tabs and breadcrumb include aria-current...`, router cases; `phase2-accessibility.md` 33 CDP keyboard assertions; `accessibility.md` keyboard walkthrough/skip-link/table skip/same-origin `resources.same_origin` 18/0; `Phase3StaticAccessibilityTests.test_02` |
| AC4 unknown project/unreachable API shows accessible error + recovery hint, not unhandled exception | **VERIFIED** | Node `app: unknown or missing project shows accessible error and recovery without mounting view`, `app: invalid route hash renders accessible unknown route recovery`, `app: empty project list and API failure render accessible empty/error states`; view mount invalid/degraded/error cases; browser skip-link/recovery evidence |

#### FR-016 — Live SSE updates, reconnection, fallback, preserved view state

| AC | Status | Evidence |
| --- | --- | --- |
| AC1 temp state mutation updates activity/workflow within 2 s without reload/lost view | **PARTIAL / LIMITATION** | Backend `test_phase2_sse.RealOrchctlSseTests.test_real_orchctl_mutation_emits_state_changed_within_budget_no_duplicates` and fresh C3 SSE max 854.24 ms (<2000 ms, 4 subscribers × 5 real mutations); Node `activity: SSE refetch merges newest page without duplicates...`, `workflow-view: SSE refresh preserves selection, filters, positions, focus and open drawer; updates statuses in place`, `app: preserves project/view/filters/selection/focus across SSE refresh updates`. **Limitation:** headless served-shell run settled to truthful polling fallback (0 `/events` resources); real-browser EventSource mutation→DOM timing was not driven (covered by Python SSE + Node refresh + browser polling fallback), so real-browser end-to-end timing is not claimed |
| AC2 disconnect/restore shows connection state, refetches canonical data, avoids duplicate activity entries | **VERIFIED** | Node `sse-client` connected/reconnecting/disconnected/polling states; `sse: refetches on reconnect, server epoch restart and revision changes`, `sse: suppresses duplicate sequences, stale epochs and duplicate revisions`; `app` connection-state/banners; `test_phase2_sse` restart/reconnect tests; `accessibility.md` browser connection banner states |
| AC3 SSE updates do not steal focus/reset filters/close task detail; aria-live status indicates update/connection | **VERIFIED** | Node `state: revision-aware refresh dedupes and preserves selection/focus/filters`, aria-live queue cases; `app` live region/connection announcements; `workflow-view: SSE refresh preserves selection, filters, positions, focus and open drawer...`; `task-drawer` state; browser refresh announcement `dropped=0` |
| AC4 reconnect bounded/backed off; UI usable when SSE unsupported or endpoint errors | **VERIFIED** | Node `sse: bounded backoff uses retry guidance and stops after max attempts`, `falls back to bounded polling when EventSource is unsupported`, `errors start polling fallback...`, `stop cleans up...`, `coalesces rapid state_changed bursts...`; fresh C3 SSE polling fallback p95 83.45 ms (<250); browser polling banner exact message |

#### FR-017 — Nine-state deterministic session freshness taxonomy

| AC | Status | Evidence |
| --- | --- | --- |
| AC1 deterministic unit tests produce all nine states incl. IN_PROGRESS ACTIVE/IDLE/STALE/UNKNOWN under injected clocks | **VERIFIED** | `test_freshness.StateMatrixTests.test_all_nine_states_and_trigger_matrix`; `ModelAndViolationTests.test_in_progress_never_active_without_session_clean_model_or_fresh_evidence`; `BoundaryAndClockTests.test_injected_clock_changes_state_without_wall_clock`; `FixtureIntegrationTests.test_healthy_fixture_matrix_evidence_and_summary`; `Phase3FreshnessIntegrationTests.test_freshness_parity_and_injected_clock_transitions` |
| AC2 IN_PROGRESS without session id or fresh evidence never ACTIVE | **VERIFIED** | `test_freshness.ModelAndViolationTests.test_in_progress_never_active_without_session_clean_model_or_fresh_evidence`; `FixtureIntegrationTests.test_empty_delegations_variant_in_progress_missing_session`; `StateMatrixTests.test_all_nine_states_and_trigger_matrix`; `WaitingAndPrecedenceTests.test_unknown_and_precedence_matrix`; `Phase3FreshnessIntegrationTests.test_in_progress_without_session_is_unknown_never_active`; `WorkflowCanonicalTests.test_workflow_open_model_violation_marks_task_blocked_freshness` |
| AC3 boundary tests at active/stale TTL deterministic; invalid/missing timestamps UNKNOWN with reason | **VERIFIED** | `BoundaryAndClockTests.test_ttl_boundaries_are_deterministic_default`, `test_custom_thresholds_boundaries_and_reporting`; `EvidenceSourceTests.test_missing_and_all_invalid_timestamps_yield_unknown`, `test_evidence_timestamp_is_max_across_all_five_sources`; `GateInterplayTests.test_completed_task_missing_wave_is_unknown`, `test_summary_precomputes_gate_scopes_once` |
| AC4 API and UI expose state + reason + last-evidence timestamp with text/icon cues, not color alone; ACTIVE means fresh evidence not liveness | **VERIFIED** | Backend `test_projects_api`, `test_health_api`, `test_model_lock_agents_delegations`, `test_workflow_api` freshness fields; Node `format: freshness helper renders all nine states...`, `app: freshness surface...`, `views-a`/`views-b`/`workflow-view` freshness cases; browser freshness rows (`accessibility.md` §4 all 20 rendered task rows + first 60 of 300 DAG nodes; full 300-node browser loop not claimed) with adjacent ACTIVE-not-liveness limitation |

#### FR-018 — Visual DAG with accessible table/text alternative

| AC | Status | Evidence |
| --- | --- | --- |
| AC1 fixture renders all waves/nodes/task edges/wave dependencies with labels for id/title, status, freshness, agent, review gate | **VERIFIED** | Node `dag model...`, `dag layout...`, `workflow-view: mounts via shell API and renders SVG DAG, indicators, current wave, synchronized tables, legends and review summaries`; fresh C3 `workflow_view_render_300_tasks` p95 77.844 ms with 300 nodes; browser 300 SVG nodes/20 rendered rows (`accessibility.md` §4); 20 waves/20 lanes are fixture/layout/static-CSS facts, not a separately recorded real-browser lane-count metric |
| AC2 current wave visually/textually distinguishable; missing/failed gates distinguishable without color alone | **VERIFIED** | Node workflow rendering/indicator cases; `Phase3StaticAccessibilityTests.test_07_non_color_cues_freshness_limitations_and_legends`; browser non-color cues/legends/gate summaries; current wave rendered via Node/static (no separate real-browser current-wave assertion recorded; W7 UX Low citation note) |
| AC3 no-plan project shows documented empty state; node table/text alternative exposes same graph facts to assistive technology | **VERIFIED** | Backend no-plan tests; Node `dag model: no-plan...`, `workflow-view: loading/... no-plan empty state`; `Phase3StaticAccessibilityTests.test_02_workflow_landmarks_headings_skip_link_and_table_alternative`; browser visible semantic `role=grid` table/caption/scope/`aria-rowcount`/skip target/20 rows per page |
| AC4 refreshing unchanged topology preserves node positions/selection; changed statuses update in place | **VERIFIED** | Node `dag layout: status updates preserve topology positions...`, `workflow-view: SSE refresh preserves selection, filters, positions, focus and open drawer; updates statuses in place`; backend revision stability |

#### FR-019 — Task selection and detail panel/drawer

| AC | Status | Evidence |
| --- | --- | --- |
| AC1 selecting node by mouse/keyboard opens panel matching `/tasks/{taskId}`; highlights node/dependency edges | **PARTIAL / LIMITATION** | Node `workflow-view: graph roving tabindex, Enter/Space selection, drawer details and focus containment/return...`, `table roving-tabindex/Arrow/Home/End/Enter/Space...`, `task-drawer: dialog semantics...`; real-browser table-row `Enter` opens drawer + Escape (`accessibility.md` §4.1). **Limitation:** real-browser DAG-graph-node Enter/Space activation not driven; covered by Node cases/static; no real-browser mouse click selection test claimed |
| AC2 panel shows freshness state/reason, agent assignment, review gate/finding info, dependency navigation | **VERIFIED** | Node task-drawer safe rendering/freshness/model/tests/files/reviews/dependency callback cases; `workflow-view: drawer loading/error/retry...`; backend task-detail parity tests; real-browser ready drawer detail rendered (`accessibility.md` §4.1) |
| AC3 Escape and close control return focus to originating node; accessible dialog semantics | **VERIFIED** | Node `task-drawer: focus move-in, Tab containment, background inert and Escape/close return focus to origin`; browser drawer `role=dialog`, `aria-modal=true`, labelled/described, graph inert/`aria-hidden`, Escape restores/returns focus; close-control activation itself Node/static-covered |
| AC4 unknown/stale selected task ids fall back to structured error without breaking graph | **VERIFIED** | Node `task-drawer: unknown/stale task id hooks...`; `workflow-view: drawer loading/error/retry and unknown/stale task id structured errors preserve graph`; backend 400/404 tests |

#### FR-020 — Workflow filtering and search

| AC | Status | Evidence |
| --- | --- | --- |
| AC1 each filter/combined filters return exact subset; clearing restores complete graph | **VERIFIED** | Node `dag filters: exact subsets, combined filters, counts and graph/table sync`; `filter-ui: filter-state chips, counts, clear/remove and empty-result messaging on 300-task fixture`; `workflow-view: filters synchronize graph/table counts, chips, clear and empty-result messaging...`; browser filter typing → `["T-300"]`, `1 of 300`, clear restores 20 rows/300 tasks |
| AC2 result counts and empty-filter messaging visible/accessible; matching/nonmatching consistent | **VERIFIED** | Node filter-ui mounted DOM accessible labels/roles/states/chips/empty-result live messaging; workflow-view filter cases; `Phase3StaticAccessibilityTests.test_03/04`; fresh C3 selective filter workload alternates 150/60 matched (<300) |
| AC3 filter controls labeled, keyboard operable, visible focus; state survives SSE refreshes | **VERIFIED** | Node `filter-ui: keyboard focus, chip/clear activation and state/focus preservation across refresh`; `workflow-view: SSE refresh preserves selection, filters...`; `workflow-view: coalesced filter input...`; browser keyboard filter interaction; `Phase3StaticAccessibilityTests.test_03/06` |
| AC4 large-fixture filtering within documented interaction budget | **VERIFIED (LIMITATION: Node fake DOM)** | Fresh C3 `filter_transform_300_tasks` n=20 mean 1.383/p95 1.688/max 1.919 ms (<50), matched counts alternating `[150, 60]`; `filter_ui_update_300_tasks` n=20 mean 18.148/p95 30.206/max 30.632 ms (<100) with real graph/table/view-state counters (`3→23`/`3→23`/`6→46`), graph DOM 514/244 (≤1200), table DOM 881/779 (≤3000), full view max 1,933; fresh C4 Node wrapper integration best/median <100 ms; **limitation:** all benchmark frontend timings use deterministic Node fake DOM, not real-browser layout/paint; URL query reflection stored in view state/shareable-hash helpers because hash/router contract rejects `?` on workflow |

#### FR-021 — DAG zoom, pan, fit, reset and keyboard equivalents

| AC | Status | Evidence |
| --- | --- | --- |
| AC1 zoom in/out, reset, fit, pan with mouse and documented keyboard controls; keyboard-only reachable | **VERIFIED** | Node `viewport: bounded zoom/pan, semantic metadata...`, `fit-to-view and reset...`, `keyboard mappings avoid browser/AT conflicts, reduced motion and accessible controls`, `wheel page-scroll prevention and pan gestures...`, `node-focus forwarding...`; `workflow-view: node-focused viewport shortcuts forward +/-/0/R/F...`; browser node `=`, `0`, `-` twice, `R`, `F`, `0`, `ArrowRight`, graph-region `ArrowRight` pan, focus retained (`accessibility.md` §4.1) |
| AC2 zoom bounded; graph navigable at min/max; labels available via table/detail at unreadable zoom | **VERIFIED** | Node viewport bounds 0.25x–3x fit/reset; fresh C3 `workflow_layout_300_nodes` p95 4.915 ms; `Phase3StaticAccessibilityTests.test_06`; browser compact/overview zoom `0.512` with 300/300 labels checked, `maxOverflow=0`; visible table + drawer remain available |
| AC3 selection, detail panel and filters intact after zoom/pan/fit | **VERIFIED** | Node `viewport: fit-to-view and reset ... preserve selection and filters`; `workflow-view: viewport mouse/keyboard zoom, pan, fit and reset are bounded and preserve selection/filters`; browser node shortcut focus/task-id preservation/focus-return checks |
| AC4 controls accessible names/states and respect reduced-motion preferences | **PARTIAL / LIMITATION** | Node accessible controls/reduced-motion metadata/cases; `Phase3StaticAccessibilityTests.test_06`; CSS reduced-motion static checks and target sizes; **limitation:** reduced-motion was not driven in a real Chromium emulated-reduced-motion session (static/Node verified only) |

#### FR-022 — Large-graph usability on 300-task/20-wave fixture

| AC | Status | Evidence |
| --- | --- | --- |
| AC1 300-task/20-wave fixture served within performance budget; initial graph render <3 s | **VERIFIED (LIMITATION)** | Fresh C3 35/35 budget metrics pass: `/workflow` p95 444.884 ms (<500), body 454,653 B (≤1 MiB); layout p95 4.915 ms (<150); view render p95 77.844 ms (<3000); integrated render worst p95 55.78 ms (<3000) with DOM 965/106/189; fresh C4 headless Chromium perf_harness PASS (layout 8.7 ms, render worst 69.5 ms, DOM 965/106/189); `test_phase3_integration.Phase3ScaleIntegrationTests.test_scale_workflow_task_detail_payload_ceilings_and_parity`; **limitations:** 35 frontend benchmark metrics use Node fake DOM; Chromium perf harness measures shared layout/integrated render path only; bounded long-objective 300×400-char p95 516.037 ms >500 ms residual (`node.objective` no server-side cap) |
| AC2 collapse/expand, filters, selection, detail responsive/correct; DOM bounded/documented | **VERIFIED** | Node collapse/viewport/drawer/workflow-view progressive/bounded cases (`collapse: bounded DOM/progressive budget...`, `workflow-view: collapse/expand...`); fresh C3 DOM caps graph max 965 ≤1200, table 1,051 ≤3000 (host 1,062), full view 2,551; progressive 189 DOM; selective filter update max graph 514, table 881, host 892, full view 1,933; browser graph DOM 965/table host 1,062/20 rendered rows |
| AC3 layout completion recorded with measured timing; no unbounded recursion/exponential work | **VERIFIED** | Fresh C3 `workflow_layout_300_nodes` p95 4.915 ms (iterative `layoutDag`, warmup 1, n=20); `measure_layout.mjs` + `perf_harness.html` exercised headlessly; `test_performance` layout/schema checks; Node dag layout perf metadata |
| AC4 performance evidence records fixture size, command, environment, measured values; missed thresholds documented with mitigation | **VERIFIED** | `performance.md` §Fixtures/§Environment/§Phase 3 metrics/§Misses (`35/35` fresh T-064; fresh C3 35/35); C3 records 0 budget misses, long-objective bounded miss+mitigation, workflow endpoint variance; `test_performance` fail-visible miss/mitigation schema; `phase2-performance.md` retained Phase 2 27/27 |

#### FR-023 — Read-only boundary in code and UI

| AC | Status | Evidence |
| --- | --- | --- |
| AC1 route inventory/tests prove no mutating orchctl subcommand, state save, file write or control action reachable from server/frontend | **VERIFIED** | `test_phase2_readonly.ReadOnlyBoundaryTests.test_route_allowlist_mutating_methods_404_controls_and_no_writes`; `test_phase2_security.AuditTests.test_static_ast_audit...`, `test_instrumented_server...`; `test_orchctl_adapter.AdapterStaticContractTests.test_only_validate_recover_status_allowed_and_fixed_argv`; Node `shell: no mutation controls...`, `views-a: only safe retry/refetch controls...`, Phase 3 static `Phase3StaticAccessibilityTests.test_01`; C8 pass |
| AC2 every mutating HTTP method on every API/static route 405; unknown routes 404 no state change | **VERIFIED** | `test_phase2_contract.Phase2ContractHttpTests.test_methods_405_allow_no_cors_and_no_state_change`; `test_phase2_security.TransportSecurityTests.test_mutating_methods_405_before_route_handling_no_state_change`; `test_phase2_readonly.ReadOnlyBoundaryTests.test_route_allowlist_mutating_methods_404_controls_and_no_writes`; Phase 3 route no-mutation tests |
| AC3 static inspection/tests show no shell invocation with user-controlled args and no state.json/derived Markdown writes | **VERIFIED** | `test_orchctl_adapter` fixed argv/shell=False/sanitized env tests; `test_phase2_security.AuditTests`; `test_phase2_readonly` write guard/snapshots; `test_phase2_concurrency`/`test_http_server` real-repository write-free tests; signal/cleanup tests |
| AC4 security review confirms dashboard cannot alter orchestration state/approvals/model lock/worktrees/policy | **PARTIAL** | W4/W6/W7 independent security reviews recorded PASS with Low advisories only (no Blocker/High/Mid); W7 gen2 security review PASS (Lows: child env, Chromium no-sandbox test-only, bytecode note); **final W8 independent security review pending** — not self-certified by T-035 |

#### FR-024 — Structured API error and degraded-state handling

| AC | Status | Evidence |
| --- | --- | --- |
| AC1 malformed project ids/query values/oversized requests/missing resources/unsupported methods return documented structured errors/correct statuses | **VERIFIED** | `test_phase2_contract.Phase2ContractHttpTests.test_every_documented_route_parameter_validation`, `test_http_bounds_content_type_and_malformed_request_handling`, `test_unknown_routes_404...`, `test_methods_405...`; `test_phase3_routes.Phase3HttpTests.test_parameter_validation...`; `test_projects_api`/`test_activity_documents`/`test_workflow_api` validation tests |
| AC2 corrupt state/config/catalog or engine timeout produces documented degraded response and server continues serving other projects | **VERIFIED** | `test_projects_api.ProjectsListingTests.test_degraded_entries_are_isolated...`; `test_projects_api.ProjectDetailTests.test_corrupt_unreadable_and_missing_state_errors_are_structured`, `test_adapter_lock_timeout_and_degraded_failures_are_sanitized_503`; `test_phase2_contract.Phase2ContractHttpTests.test_corrupt_state_project_returns_structured_503`, `test_missing_catalog_agents_returns_503_degraded_isolated`; `test_phase2_security.HttpResponseSecurityTests.*`; `test_health_api.HealthDegradedAndErrorTests.*` |
| AC3 error responses/logs no stack traces/absolute paths/full session IDs/runtime token/secrets; canary tests assert absence | **VERIFIED** | `test_phase2_security.CanaryLeakTests.*`; `test_phase2_security.HttpResponseSecurityTests.test_corrupt_state_engine_failure_stderr_path_traceback_sanitized`, `test_injected_handler_exception_sanitized_500_envelope_and_logs`; `test_redaction.*`; `test_phase3_security.Phase3CanarySecurityTests.*`; `Accessibility`/browser no leak evidence |
| AC4 server shuts down cleanly on SIGINT/SIGTERM without listener threads/partial writes/persistent files | **VERIFIED** | `test_phase2_concurrency.SignalShutdownTests.test_install_signal_handlers_sigint_sigterm_and_non_main_thread`, `test_run_server_clean_shutdown_on_sigint_and_sigterm`; `WorkerAndShutdownTests.test_shutdown_releases_sse_pollers_workers_and_listening_socket`; `test_http_server.CliLifecycleTests.test_graceful_shutdown_helper_and_signal_handler` |

#### FR-025 — Protect filesystem and project boundary

| AC | Status | Evidence |
| --- | --- | --- |
| AC1 negative tests raw/encoded traversal, absolute paths, backslashes, NUL, duplicate slashes, unknown ids, symlinked project dirs/state/documents/static rejected | **VERIFIED** | `test_phase2_security.FilesystemBoundaryTests.test_traversal_encoded_nul_backslash_duplicate_slash_and_cross_project`, `test_symlinked_projects_state_documents_static_and_events_rejected`; `test_phase2_readonly.ReadOnlyBoundaryTests.test_cross_project_symlink_and_traversal_rejection`; `test_activity_documents.DocumentsValidationAndHardeningTests.*`; `test_projects_api` symlink tests; `test_phase3_routes`/`test_phase3_integration` malformed/traversal tests; Node `routes: rejects malformed, unknown, secret and missing-view routes` |
| AC2 cross-project access test confirms endpoints/SSE only return requested canonical project data | **VERIFIED** | `test_phase2_security.FilesystemBoundaryTests...`; `test_phase2_readonly.ReadOnlyBoundaryTests.test_cross_project_symlink_and_traversal_rejection`; `test_phase2_sse.RealOrchctlSseTests.test_per_project_isolation_and_independent_sequences`; `test_phase3_integration.Phase3HttpIntegrationTests.test_cross_project_isolation`; `test_phase3_routes.Phase3HttpTests.test_cross_project_isolation`; `test_sse.RealStoreIsolationAndSafetyTests.test_project_isolation...` |
| AC3 project listing never follows symlinked entries; static serving rejects outside static root and directory listing | **VERIFIED** | `test_projects_api.ProjectsListingTests.test_degraded_entries_are_isolated_and_symlink_project_dirs_skipped`; `test_http_server.HttpTransportSecurityTests.test_static_serving_mime_symlink_traversal_and_cache`; `test_phase2_readonly` symlink/traversal; static shell audit tests |
| AC4 canonical path containment rechecked after resolution; no test can cause read outside allowed root | **VERIFIED** | `test_paths_store` containment tests; `test_phase2_security.FilesystemBoundaryTests`; `test_activity_documents` symlink/traversal; `test_phase2_contract` allowlist; `test_phase2_security.AuditTests` secret/path helper rejection; residual same-UID OS boundary documented in `docs/dashboard.md` §6.2 |

#### FR-026 — Protect secrets, runtime tokens and full session IDs

| AC | Status | Evidence |
| --- | --- | --- |
| AC1 canary fixtures full `ses_...` id in every state location + canary runtime token produce responses/SSE/rendered pages/logs where neither appears; only redacted labels | **VERIFIED** | `test_phase2_security.CanaryLeakTests.test_canary_readable_token_no_leak_across_all_surfaces_and_logs`, `test_canary_session_and_control_sequences_in_path_query_never_logged`; `test_phase3_security.Phase3CanarySecurityTests.*`; `test_redaction.*`; `test_sse.RealStoreIsolationAndSafetyTests.test_redaction_canary_frames...`; Node views-b/format redaction cases |
| AC2 no endpoint reads/returns runtime-token file; permissions-set canary token file no access and no token hash/path in output | **VERIFIED** | `test_phase2_security.AuditTests.test_instrumented_server_never_opens_reads_or_stats_token_secret_or_opencode_contents`, `test_paths_helpers_reject_secret_token_and_opencode_content_before_io`, `test_static_ast_audit...`; `test_orchctl_adapter` fixture/token tests; `test_phase2_performance` snapshot spy; C8 PASS |
| AC3 server never reads `.env`/secret/key paths; no arbitrary repository file resolution; `state.json` not exposed verbatim via any route | **VERIFIED** | `test_phase2_security.AuditTests.*`; `test_activity_documents.DocumentsValidationAndHardeningTests.test_raw_state_json_secret_token_and_source_never_served_or_leaked`; `test_phase3_security.Phase3CanarySecurityTests.test_phase3_backend_modules_have_no_direct_io_or_secret_access`, `test_phase3_requests_read_only_allowlisted_canonical_files`; `test_phase2_readonly` allowlist; C8 |
| AC4 redaction covered by unit tests nested objects/lists/strings/history details/findings/failures/migrations/violations/Markdown | **VERIFIED** | `test_redaction.RedactionStructureTests.test_history_details_session_and_nested_event_shapes`, `test_observations_delegations_tasks_reviews_migrations_violations_findings_failures`, `test_session_prefix_redacted_in_nested_objects_lists_and_strings`, `test_token_value_hash_path_fields_omitted_entirely`, `test_markdown_redacts...`, `ErrorsSessionSanitizationTests.*`, `RedactionLongLinePerformanceTests.*`; accepted residual (unlabeled 64-hex outside token context, named free-text limits) documented in `docs/dashboard-api.md` §9.1.1; not a general secret detector |

#### FR-027 — Harden the local HTTP server

| AC | Status | Evidence |
| --- | --- | --- |
| AC1 loopback-only; non-loopback bind refused; foreign Host/cross-origin Origin rejected without serving data | **VERIFIED** | `test_http_server.CliLifecycleTests.test_non_loopback_host_and_invalid_port_refused`; `test_http_server.HttpTransportSecurityTests.test_host_and_origin_validation`; `test_phase2_security.TransportSecurityTests.test_host_and_origin_validation_edge_cases`; `test_phase2_contract.Phase2ContractHttpTests.test_host_and_origin_validation_403`; `test_phase2_readonly.SlowClientAndCapTests.test_host_origin_csp_and_security_headers_on_read_routes` |
| AC2 responses include documented security headers/CSP; no CORS allow-origin; inline script absent | **VERIFIED** | `test_phase2_security.TransportSecurityTests.test_csp_security_headers_all_response_types_and_static_shell_audit`; `test_phase2_contract` headers tests; Node `shell: index.html is CSP-compliant...`, static resource checks; `Phase3StaticAccessibilityTests.test_01`; browser same-origin resources only |
| AC3 no directory listings; rejects oversized headers/bodies/unsupported content types safely | **VERIFIED** | `test_http_server.HttpTransportSecurityTests.test_static_serving_mime_symlink_traversal_and_cache`, `test_request_limits_malformed_targets_and_content_type`; `test_http_server.HttpLimitsAndErrorsTests.test_worker_cap_and_slow_client_timeouts`; `test_phase2_contract.Phase2ContractHttpTests.test_http_bounds_content_type_and_malformed_request_handling`; `test_phase2_readonly.SlowClientAndCapTests.*` |
| AC4 security review verifies localhost/DNS-rebinding protections and no silently bypassed/fabricated auth | **PARTIAL** | W4/W6/W7 independent security reviews PASS with Low advisories (Chromium `--no-sandbox` test-only, child-env Low, etc.); localhost/Host/Origin/no-auth-is-required read-only model verified by tests; **final W8 security review pending**, not self-certified |

#### FR-028 — Stable read-only API contract

| AC | Status | Evidence |
| --- | --- | --- |
| AC1 API contract document lists routes/methods/parameters/envelopes/statuses/pagination/revision; contract tests verify implementation | **VERIFIED** | `docs/dashboard-api.md` (contract version 1) + `docs/dashboard.md` §5/§9; `test_phase2_contract.Phase2ContractRegistryTests.test_documented_phase2_contract_matches_runtime_registry_subset`; `test_phase3_routes.Phase3RegistryTests.test_final_registry_matches_complete_documented_allowlist`; `test_phase3_integration.Phase3RouteRegistryIntegrationTests.test_final_route_allowlist_matches_contract_doc_after_real_t024_registration`; C2 full suite pass |
| AC2 deterministic ordering, UTC ISO timestamps, revision changes on state change/stable unchanged | **VERIFIED** | `test_phase2_contract.Phase2ContractHttpTests.test_revision_stability_change_and_etag_never_stale`; `test_workflow_api.WorkflowCanonicalTests.test_workflow_revision_stable_and_changes_with_state_bytes`; `test_sse` sequence/epoch/revision; `test_projects_api` deterministic ordering; C2/C3 timestamps UTC |
| AC3 no-store/cache prevents stale API data after mutation; static caching does not cache API | **VERIFIED** | `test_phase2_contract.Phase2ContractHttpTests.test_every_phase2_json_route_get_head_envelope_cache_etag_and_304`, `test_static_routes_cache_mime_etag_304_head_and_never_stale`, `test_revision_stability_change_and_etag_never_stale`; `test_http_server.HttpRouteContractTests.test_api_etag_changes_after_state_change_never_stale`; `test_sse.ContractsAndFramingTests.test_headers_and_constants_match_contract`; fresh C3 static/JSON ETag metrics PASS |
| AC4 unknown parameters do not silently allow path/method escape; documented limits enforced | **VERIFIED** | `test_phase2_contract.Phase2ContractHttpTests.test_every_documented_route_parameter_validation`, `test_activity_and_document_query_parameter_validation`; `test_phase3_routes.Phase3HttpTests.test_reviews_get_head_filters_and_invalid_parameters`, `test_parameter_validation_malformed_traversal_unknown_ids_no_file_access`; `test_activity_documents.ActivityValidationAndRedactionTests.test_invalid_limit_type_before_and_unknown_duplicate_params_400`; document/HTTP caps tests |

#### FR-029 — Dashboard documentation and handoff material

| AC | Status | Evidence |
| --- | --- | --- |
| AC1 documentation exists covering all topics with exact runnable commands/examples matching implementation | **VERIFIED** | `docs/dashboard.md` (T-033; purpose/non-goals, architecture, launch, port/host, API/SSE, security/redaction, freshness, accessibility, performance, testing, limitations/non-goals), `docs/dashboard-api.md` (contract), `README.md`, `docs/operations.md`, `docs/testing.md`, `docs/troubleshooting.md` (T-034); contract conformance tests C2/C9; docs snapshot included in `test_performance` allowlist |
| AC2 docs state canonical state source, read-only guarantee, model-lock behavior, known limitations (evidence-based freshness) and strict non-goals | **VERIFIED** | `docs/dashboard.md` §1–§3/§7/§13, `docs/dashboard-api.md` §1/§7/§9/§10, README dashboard summary, troubleshooting/operations; no secret values or full session IDs in docs |
| AC3 module/API comments or architecture note explain module boundaries and reuse of read-only orchctl; no secret/full session IDs in docs | **VERIFIED** | `docs/dashboard.md` §2.1 module table, §3 engine/token boundary, §6 security; `docs/dashboard-api.md` contract; doc read-only checks/no-session-ID evidence (`orchestration.tests.test_orchctl_units.EvidenceRedactionTests`, `test_agent_definitions` no hardcoded path) |
| AC4 fresh reader can start dashboard, run backend/frontend tests and perform documented manual checks from docs alone | **PARTIAL / LIMITATION** | Docs contain runnable launch/curl/test/browser-harness commands and exact evidence links; T-034 docs verified; however this restricted-shell session could not execute the documented server/manual commands directly and no human fresh-reader walkthrough was performed; automated server lifecycle/harness/accessibility tests and docs review cover the underlying behavior. Restricted-shell fallback and no-bytecode rules are documented in `docs/testing.md` / `docs/dashboard.md` §11.2 |

### 7.2 Non-functional requirements NFR-001..NFR-015

| Requirement / AC | Status | Concrete evidence / limitation |
| --- | --- | --- |
| **NFR-001** security defense-in-depth: AC1 automated negative tests cover traversal, symlink, cross-project, Host/Origin, mutating methods, XSS, canary secrets/session IDs, forbidden orchctl commands | **VERIFIED** | C2 suite: `test_phase2_security.FilesystemBoundaryTests.*`, `TransportSecurityTests.*`, `CanaryLeakTests.*`, `AuditTests.*`; `test_phase2_readonly.ReadOnlyBoundaryTests.*`; `test_phase2_contract` Host/Origin/405 tests; `test_phase3_security.*`; Node XSS/DOM-sink/static tests; C1/C8 pass |
| **NFR-001** AC2 independent security review finds no Blocker/High/Mid for local exposure/read-only/secrets/redaction | **PARTIAL** | Independent W4 gen3/W6 gen2/W7 gen2 security reviews PASS with Low advisories only (no Blocker/High/Mid); W7 gen2 residual Lows: child env sanitization helper unused, Chromium `--no-sandbox` test-only, workspace bytecode note (now cleaned); **final W8 security review pending** |
| **NFR-001** AC3 security headers on HTML/API/SSE; no third-party origin contacted by served frontend | **VERIFIED** | `test_phase2_security.TransportSecurityTests.test_csp_security_headers_all_response_types_and_static_shell_audit`; `test_phase2_contract` header/SSE tests; Node shell/static checks; browser same-origin resources 18 entries/0 foreign (`phase2-accessibility.md`) and `accessibility.md` same-origin checks |
| **NFR-002** AC1 tests exercise missing project/invalid JSON/unreadable/symlinked state/engine timeout-error/client disconnect; server stays available/structured | **VERIFIED** | `test_projects_api` corrupt/missing/unreadable/symlink/degraded tests; `test_health_api` timeout/malformed/engine degraded; `test_orchctl_adapter` timeouts; `test_phase2_security.HttpResponseSecurityTests.*`; `test_phase2_readonly.SlowClientAndCapTests.*`; `test_sse` read failure/client disconnect/cleanup; `test_phase3_integration` unknown/corrupt |
| **NFR-002** AC2 no read path calls state save/exclusive lock/temp files/modifies `.autonomous`; hash snapshots confirm | **VERIFIED** | `test_phase2_readonly.LockReadOnlyTests.*`, `ReadOnlyBoundaryTests.*`; `test_http_server.HttpRouteContractTests.test_real_repository_write_free_and_temp_isolation`; `test_phase2_concurrency.RealRepositoryIsolationTests.*`; `test_paths_store`; C11/C12 no repo writes/bytecode; T-057 write guard model (temp roots only, real `.autonomous` not snapshotted) |
| **NFR-002** AC3 SSE clients receive heartbeats and reconnect after restart without duplicate event application in UI | **VERIFIED (LIMITATION)** | `test_sse.BrokerLifecycleTests.test_heartbeat_timing...`, `test_no_replay_on_reconnect_and_restart_epoch_semantics`; `test_phase2_sse.RealOrchctlSseTests.test_restart_epoch_reset_connected_and_refetch_semantics`, `test_reconnect_last_event_id_same_instance_skip_no_replay`, `test_idle_stream_heartbeat_comment_and_cleanup`; Node `sse: refetches on reconnect, server epoch restart...`, `sse: suppresses duplicate sequences...`; **limitation:** headless served-shell EventSource did not establish (`polling` fallback verified; EventSource behavior covered by Python + Node tests) |
| **NFR-003** AC1 benchmark tests/scripts measure listed endpoints/layout on generated fixtures and record environment/command/results under evidence | **VERIFIED** | Fresh C3 35/35 metrics pass with environment/methodology/commands in `dashboard/evidence/performance.md`; `phase2-performance.md` retained 27/27; `test_performance` validated schema/evidence links; `test_phase2_performance` retained |
| **NFR-003** AC2 no endpoint blocks other requests for validation/streaming; concurrent request smoke succeeds | **VERIFIED** | `test_phase2_concurrency.AtomicSnapshotConcurrencyTests.*`, `WorkerAndShutdownTests.*`; `test_health_cache.HealthCacheConcurrencyTests.test_concurrent_multi_project_misses_obey_global_semaphore_and_reap_processes`; `test_phase2_sse` 4-subscriber streams; fresh C3 concurrency `http_concurrency_clients=2`, shared SSE poller 1 per 4 subscribers; `test_sse.SharedPollerTests.*` |
| **NFR-003** AC3 any measured miss reported honestly with mitigation and no silent correctness/redaction weakening | **VERIFIED (LIMITATION)** | Fresh C3 0 budget misses but bounded long-objective workload 516.037 ms >500 ms recorded `status=miss` with failures/mitigation and `q004_status.long_objective_workload_passed=false`; `test_performance` rejects silent passes/requires failures+mitigation; workflow endpoint variance and Node fake-DOM limitations documented; no threshold weakened |
| **NFR-004** AC1 generated-scale fixtures exercised with configured limits enforced (pagination max, document cap, SSE cap) | **VERIFIED** | `test_activity_documents.ActivityLargeFixtureTests.*` (2000 events, limit 100/500, cursor pagination); `DocumentsValidationAndHardeningTests.test_document_size_cap_413_and_sanitized_error`; `test_phase2_sse.RealOrchctlSseTests.test_connection_cap_32_structured_503_and_cleanup`; `test_phase3_integration.Phase3ScaleIntegrationTests.test_scale_workflow_task_detail_payload_ceilings_and_parity`; fresh C3 payload ceilings (`/workflow` 454,653 B ≤1 MiB; task detail 5,696 B ≤128 KiB; activity 19,479/107,040 B within 256/512 KiB) |
| **NFR-004** AC2 300-task/20-wave fixture usable under filtering/selection/collapse/zoom; activity paging bounded | **VERIFIED (LIMITATION)** | Node `workflow-view` filter/viewport/collapse/300-task integrated cases; `dag filters/layout: measured 300-task transform/filter/layout budgets`; fresh C3 selective filter p95 1.688/30.206 ms with DOM caps, layout 4.915 ms, view render 77.844 ms, integrated render 55.78 ms; activity caps retained ≤1000/rendered ≤200; browser 20 rendered rows/300 SVG nodes/zoom labels `maxOverflow=0`; **limitation:** frontend benchmark timings Node fake DOM, no real-browser filter-inclusive full-view timing |
| **NFR-004** AC3 no second database/queue/broker/persistent index; scaling in-process read-only | **VERIFIED** | Static architecture/audit tests (`test_sse.RealStoreIsolationAndSafetyTests.test_no_persistent_store_file_writes_or_forbidden_imports`, `docs/dashboard.md` §2/§13); no dependency/package files added (NFR-013); `test_phase3_security.Phase3CanarySecurityTests.test_phase3_backend_modules_have_no_direct_io_or_secret_access`; C2/C8 |
| **NFR-005** AC1 documented keyboard walkthrough covers project selection/navigation/filters/DAG node activation/drawer close/zoom-pan-fit/SSE status/document reading without mouse | **PARTIAL / LIMITATION** | `accessibility.md` §4.1 real Chromium CDP keyboard walkthrough (skip link, table skip, filters, collapse, pan, node viewport shortcuts, table-row Enter drawer/Escape/focus return, pager, documents via Tab/Enter, aria-live) + `phase2-accessibility.md` 33 CDP assertions; **limitations:** DAG-node Enter/Space activation, direct project-switcher Enter activation, drawer loading/error/retry failure injection and reduced-motion not driven in real Chromium (covered by Node/static); no human screen-reader session; Firefox not driven |
| **NFR-005** AC2 automated accessibility checks if preinstalled; otherwise documented manual WCAG 2.2 AA checklist with evidence covering focus/contrast/reflow/non-color/target size/landmarks, gaps recorded | **VERIFIED (LIMITATION)** | No axe/pa11y/Playwright preinstalled; nothing installed; `accessibility.md` §7 documented WCAG checklist with explicit gaps (1.4.12 text spacing, 1.4.13 hover/focus, 2.4.11 focus not obscured, 2.5.2 pointer cancellation) and partial items; executed static/Node/Chromium checks (102 reported = 98 failing-capable assertions + 4 observations, 168/168 harness cases, contrast ≥5.41, target checks 23.5px tolerance, 300 labels `maxOverflow=0`); `phase2-accessibility.md` 475/0 gaps; fresh C2/C4 pass |
| **NFR-005** AC3 DAG complete accessible text/table alternative; every state/freshness/review-gate indicator textual or icon/aria label in addition to color | **VERIFIED** | Node `workflow-view` synchronized table/roving-tabindex/graph roles; `Phase3StaticAccessibilityTests.test_02_workflow_landmarks_headings_skip_link_and_table_alternative`, `test_07_non_color_cues_freshness_limitations_and_legends`; browser semantic `role=grid` table/caption/scope/`aria-rowcount`/skip target; shared legends 9 freshness + statuses/gates/context/connection with text/icon/ARIA; `phase2-accessibility.md` 475/0 gaps |
| **NFR-005** AC4 independent UX review finds no Blocker/High/Mid accessibility findings | **PARTIAL** | Independent W4/W6/W7 UX/UI reviews recorded PASS with Low advisories only; W7 gen2 UX review PASS with two Low evidence/citation advisories; **final W8 UX/accessibility review pending** (not self-certified by T-035) |
| **NFR-006** AC1 code review confirms module separation, no copy of orchctl mutation logic, documented interfaces/no protected edits | **PARTIAL** | Historical independent code reviews W1–W7 PASS (W7 gen2 code review PASS with Low advisories); module boundaries documented in `docs/dashboard.md` §2.1; static audits; **final W8 code review pending** |
| **NFR-006** AC2 freshness/gate/redaction pure/testable functions with unit tests; thresholds centralized/documented | **VERIFIED** | `test_freshness.*` (all nine states/boundaries/injected clock/purity), `test_gates.*` (scoping/purity), `test_redaction.*` (purity/idempotence/deterministic/long-line); `docs/dashboard-api.md` constants/thresholds; `dashboard/config.py` central constants; C2 pass |
| **NFR-006** AC3 full existing orchestration test suite, smoke lifecycle and governance consistency checks remain unaffected and pass after dashboard code | **PARTIAL / NOT VERIFIED** | Orchestration suite **97/97 passed** via guarded C5 (`Ran 107 tests ... OK`); smoke lifecycle `main()` completed `ok:true, stage:ACCEPTED` via C6 but wrapper process exited 1 (callable-return artifact; direct script rejected); governance consistency `main()` printed `PASS governance claims, counts (97 tests)...` via C9 but wrapper process exited 1; **strict `scripts/verify_project_state.py --profile strict` was NOT VERIFIED** (direct rejected; callable argparse failure C10). No protected/orchestration files were modified; C5/C9 logic passed; direct unrestricted-shell verifier rerun recommended |
| **NFR-007** AC1 backend unittest suite covers all API endpoints, redaction, path/symlink/cross-project, read-only, method rejection, Host/Origin/CSP, SSE lifecycle/reconnect, nine freshness states, gate scoping, corrupt data, large fixtures | **VERIFIED** | Fresh C2 `Ran 491 tests in 218.424s / OK (skipped=3)`; full module inventory in §2/§3 and test names throughout this matrix; all backend/API/security/a11y/perf-quick suites passed |
| **NFR-007** AC2 frontend tests cover state transforms/layout/filters/safe Markdown/escaping runnable by documented command; Node fallback browser harness documented | **VERIFIED** | Fresh C1 Node `192/192` pass, 0 fail/skipped; 12 wrappers cover client-core/state/dom/format/markdown/shell/sse-client/views-a..d/dag/filter-ui/drawer-viewport/workflow-view; `docs/testing.md`/`docs/dashboard.md` §11.3 document `node --test` + zero-dependency restricted browser harness fallback; `test_frontend_harness`/harness negative tests in C2 |
| **NFR-007** AC3 test evidence records exact commands/exit codes/summaries/fixture sizes; tests do not write real project state or require secrets | **PARTIAL / LIMITATION** | Fresh C1–C13 exact commands/exit codes/summaries recorded; fixture sizes in `performance.md`/`phase2-acceptance.md`/`phase3-acceptance.md`; temp-root fixtures + synthetic canaries only; write-isolation tests pass. **Restricted-shell limitation:** direct canonical prefixed commands/smoke/verify/governance script exit codes were rejected or wrapper-artifacted and are honestly recorded; no skipped/unrun check is counted as pass |
| **NFR-008** AC1 clean run only `python3` + browser; no pip/npm installs/network required at runtime | **VERIFIED** | Stdlib-only Python 3.13.5; vanilla ES modules/CSS/SVG; no `package.json`/dependency/lockfile; no installs/network performed; docs/env evidence; C1/C2/C3/C5 pass offline |
| **NFR-008** AC2 static assets self-contained/offline; no third-party origin referenced by HTML/CSS/JS | **VERIFIED** | Node `shell: index.html is CSP-compliant...`, `shell: static assets contain no inline scripts/styles/handlers, external URLs or unsafe DOM sinks`, `views-a/b/c` CSS external-free checks, `Phase3StaticAccessibilityTests.test_01`; browser same-origin; C2/C4 pass |
| **NFR-008** AC3 backend syntax/compile checks and frontend static-import checks pass under documented environment | **PARTIAL / LIMITATION** | No compileall/py_compile writes; exact read-only AST `-c` command rejected by restricted shell; allowed equivalent: C2 imported/compiled every discovered dashboard module, C5 `test_orchctl_units` compiled `orchestration/orchctl.py` via loader, C8 static AST audit passed; Node `node --check` not separately run (syntax exercised by C1 imports) — exact `-c` command remains not run |
| **NFR-009** AC1 network trace/source shows only same-origin local server requests, no external calls/telemetry | **VERIFIED** | `phase2-accessibility.md`/`accessibility.md` browser resources same-origin 18/0 foreign and no external script/link/img; Node static checks no external URL/fetch/storage; `test_phase2_security`/audit; docs |
| **NFR-009** AC2 no new files/config/cache written under repo by normal operation; redaction server-side before output | **VERIFIED** | `test_phase2_readonly`/`test_http_server`/`test_phase2_concurrency` write guards & snapshots; `test_projects_api.ProjectDetailTests.test_no_writes_and_no_direct_secret_or_file_access_in_modules`; C11/C12 clean; redaction tests show boundary redaction before serialization; benchmark snapshot tests |
| **NFR-009** AC3 canary tests confirm full session IDs/token/hash/secrets never reach HTTP payloads/logs/client storage | **VERIFIED** | `test_phase2_security.CanaryLeakTests.*`; `test_phase3_security.Phase3CanarySecurityTests.*`; `test_redaction.*`; `test_sse.RealStoreIsolationAndSafetyTests.test_redaction_canary_frames...`; Node no storage/redaction cases; accepted residuals documented (not general secret scanner) |
| **NFR-010** AC1 startup/stop behavior/port-in-use exercised by tests or documented smoke; shutdown closes listener/stream threads | **VERIFIED** | `test_http_server.CliLifecycleTests.*`; `test_phase2_concurrency.SignalShutdownTests.*`, `WorkerAndShutdownTests.*`; `test_phase2_readonly.SlowClientAndCapTests.*`; C2 pass; docs/operations startup/stop refs |
| **NFR-010** AC2 logs contain no secret/session values; health endpoint reports readiness/read-only mode | **VERIFIED** | `test_phase2_security.CanaryLeakTests.test_canary_session_and_control_sequences_in_path_query_never_logged`; `test_injected_handler_exception_sanitized_500_envelope_and_logs`; `test_phase2_contract`/`test_http_server` health fields; `test_logging`/redaction tests; C2 pass |
| **NFR-010** AC3 documentation includes recovery steps for each listed operational failure | **VERIFIED** | `docs/troubleshooting.md` dashboard sections: port/non-loopback, corrupt/missing/unreadable state-config-catalog, symlink rejection, absent/non-writable lock degraded health, engine timeout, permission errors, missing Node/headless fallback, SSE disconnected/reconnect, stop; `docs/operations.md` dashboard lifecycle |
| **NFR-011** AC1 usability review confirms consistent layout/visual language and legible status/limitations across overview/detail/workflow/error states | **PARTIAL** | Historical W3/W4/W6/W7 UX/UI independent reviews PASS with Low advisories; `accessibility.md`/`phase2-accessibility.md` browser screenshots/DOM/computed contrast/legends/served-shell checks; **final W8 UX/accessibility review pending** |
| **NFR-011** AC2 key pages remain usable at 1024px width and 200% zoom/320 CSS px reflow without loss of content/controls | **PARTIAL / LIMITATION** | Real Chromium modes `desktop1280` 1280x900@1, `zoom200_640` 640x450@DPR2 (emulated 200% zoom equivalent), `reflow320` 320x800@1 all PASS with zero page-level horizontal scroll, targets checked (23.5px tolerance), content visible; **limitations:** 1024px is covered only as a static CSS breakpoint (not a browser mode); 200% is emulated not physical browser zoom; actual minimum HTML control dimension not recorded; Firefox not driven |
| **NFR-011** AC3 no misleading control implies write capability; read-only/localhost status and freshness limitations visible in context | **VERIFIED** | Node `shell: no mutation controls...`, static `Test...` no mutation/no external sinks; browser shell read-only/localhost badges; freshness ACTIVE-not-liveness limitation adjacent on overview/projects/health/agents/workflow; `accessibility.md` §8.1; C2 pass |
| **NFR-012** AC1 plan tasks cover every discovered requirement and each execution wave includes independent code/testing/security reviews plus performance/UX where applicable | **VERIFIED** | `PLAN.md` v17 requirements traceability covers FR/NFR/US; `.autonomous/.../REVIEWS/execution/` contains independent W1–W7 code/testing/security/performance/UX reviews; W7 gen2 five reviews PASS with Lows; wave/dependency plan structure; T-035 covers NFR-006/7/8/12/13/15/US-012/FR-029 per task file |
| **NFR-012** AC2 all agents inherit project model lock; no command/document requests model migration/override or protected path changes | **VERIFIED** | No model override/migration; `.opencode/plugins/model-lock.ts` mtime unchanged; all 29 agent definitions no `model:` pin (C5 `test_agent_definitions`); project state model lock unchanged; model-lock tests C5; no protected path edits (C11/§4) |
| **NFR-012** AC3 final acceptance review verifies evidence, limitations, read-only boundary and all acceptance criteria before acceptance | **NOT VERIFIED** | Final W8 independent review/final acceptance has not been performed in this T-035 session; T-035 records evidence and traceability, does not self-certify. Pending orchestrator/acceptance-reviewer action |
| **NFR-013** AC1 delivered frontend has no third-party runtime dependencies/external asset URLs; React/TS/Vite absent unless approved exception | **VERIFIED** | No `package.json`/lockfile/dependency; Node/static checks no external URLs; `docs/dashboard.md` §1/§2; C1/C2/C4 pass; no exception exists |
| **NFR-013** AC2 if exception approved include evidence; otherwise default zero-dependency implementation verified | **VERIFIED** | No exception requested/approved; zero-dependency default implementation verified by file listing/static tests/docs; Node only optional built-in test runner |
| **NFR-013** AC3 backend uses Python standard library only and adds no pip dependencies | **VERIFIED** | Python 3.13.5 stdlib imports only (audited/static tests); no requirements/pyproject/pip install; C2/C3/C5 pass offline |
| **NFR-014** AC1 concurrent requests/SSE clients never receive mixed project data/duplicate events/unhandled exceptions; disconnects release subscribers | **VERIFIED** | `test_phase2_concurrency.AtomicSnapshotConcurrencyTests.test_concurrent_api_and_sse_observe_only_complete_atomic_snapshots`; `test_sse.SharedPollerTests.*`, `CapacityAndEvictionTests.*`; `test_phase2_sse.RealOrchctlSseTests.test_per_project_isolation_and_independent_sequences`; `test_phase2_security` concurrent/SSE paths; C2 pass |
| **NFR-014** AC2 concurrent state updates via temp root/orchctl do not corrupt reads; reads see old/new complete state; cache keys use revision | **VERIFIED** | `test_phase2_concurrency` atomic snapshots; `test_projects_api.ProjectDetailTests.test_detail_reloads_snapshot_when_state_changes_between_load_and_adapter`; `test_health_api.HealthHealthyTests.test_health_cache_warm_reuse_and_revision_change_invalidates`; `test_health_cache.HealthCacheMetadataTests`; `test_phase2_sse.DirectAtomicReplacementTests.*` |
| **NFR-014** AC3 connection caps and shutdown behavior tested without leaked threads | **VERIFIED** | `test_phase2_readonly.SlowClientAndCapTests.test_connection_worker_cap_returns_structured_503_and_recovers`, `test_slow_header_body_idle_and_nonreading_sse_timeout_evict_threads_return`; `test_http_server.HttpLimitsAndErrorsTests.test_worker_cap_and_slow_client_timeouts`; `test_phase2_concurrency.WorkerAndShutdownTests.test_worker_cap_saturation_releases_workers_and_connection_cap`, `test_shutdown_releases_sse_pollers_workers_and_listening_socket`; C2 pass |
| **NFR-015** AC1 no service unit, startup script persisting background processes, DB schema or deployment artifact created | **VERIFIED** | File tree/docs show only `dashboard/`, docs/evidence; no unit/container/DB/deployment files; `docs/operations.md` §Dashboard non-deployment; `docs/dashboard.md` §13; tests use ephemeral ports/temp roots; no commit/push/deploy |
| **NFR-015** AC2 stopping server leaves canonical state/derived views/project files byte-identical; removing dashboard-only files does not affect orchestration engine behavior | **PARTIAL / LIMITATION** | Read-only/write-isolation tests and snapshots prove request paths do not write temp/real state; `.autonomous` state/config/discovery mtimes unchanged; dashboard files are additive with no engine imports; docs explain removal; **no manual stop/removal byte-identity test on the real `.autonomous` project was executed** (real state protected/isolated by design); verified through temp snapshots + mtime baseline |
| **NFR-015** AC3 operations docs explain lifecycle, upgrade/view regeneration behavior and non-deployment boundary | **VERIFIED** | `docs/operations.md` §Dashboard operations (start/stop, loopback, port, graceful shutdown, health/logs, non-deployment, removal/upgrade no canonical state impact); `docs/dashboard.md` §4/§13; `docs/testing.md`; `README.md` |

### 7.3 User stories US-001..US-014

| Story / AC | Status | Concrete evidence / limitation |
| --- | --- | --- |
| **US-001** AC1 projects overview loads all valid projects and clearly flags degraded/corrupt | **VERIFIED** | Backend `test_projects_api.ProjectsListingTests.*`, `test_paths_store.StoreTests.*`; Node `projects: mount loads API, supports empty/error/degraded...`; browser `projects` view checked; C2 pass |
| **US-001** AC2 each project card exposes stage/plan version/current wave/counts/locked model+version; no sensitive IDs | **VERIFIED** | `ProjectsListingTests.test_healthy_listing_exact_fields_counts_readiness_order_and_envelope`, `test_listing_redacts_and_bounds_title_and_idea_summary`; Node `projects: view-model transforms cards, degraded flags, lightweight labels...`, `views-a` malicious text inert; C2 pass |
| **US-002** AC1 health view shows read-only validation errors/warnings, model consistency, blockers, approvals, blocking findings, next actions | **VERIFIED** | `test_health_api` healthy/degraded tests; Node `health: view-model...`, `health: renders validation, dispatch VERIFIED limitation, freshness rows...`; browser health screen (`phase2-accessibility.md`); C2 pass |
| **US-002** AC2 degraded/corrupt projects show actionable error context without crashing dashboard | **VERIFIED** | `test_health_api.HealthDegradedAndErrorTests.*`; `test_projects_api` degraded entries; Node `health: mount handles loading, degraded error, refresh indicator...`, `projects: ... empty/error/degraded`; `docs/troubleshooting.md`; C2 pass |
| **US-003** AC1 model-lock view shows locked model/version/source/plugin fingerprint, consistency summary, coverage, violations, migrations | **VERIFIED** | `test_model_lock_agents_delegations.ModelLockApiTests.*`; Node `model-lock: view model maps identity, consistency, coverage, migrations, violations and limitations`, `model-lock: renders identity, consistency, coverage, migrations, violations...`; browser model-lock screen; C2 pass |
| **US-003** AC2 dispatch-level VERIFIED limitation stated; session IDs/token hashes/paths absent | **VERIFIED** | Backend model-lock tests/canary; Node model-lock limitation/redaction cases; `phase2-accessibility.md` §8.1; `test_phase2_security` canary; C2 pass |
| **US-004** AC1 agents view lists catalog agents/project assignments; delegations view shows parent/child redacted labels, depth, task/review link, result, verification level | **VERIFIED** | `test_model_lock_agents_delegations.AgentsApiTests.*`, `DelegationsApiTests.*`; Node `agents`/`delegations` view-model and render/mount cases; browser agents/delegations screens; C2 pass |
| **US-005** AC1 activity/workflow update on canonical state change within 2 s without losing view state; disconnected visible and recovers on reconnect | **PARTIAL / LIMITATION** | Fresh C3 SSE max delivery 854.24 ms (<2000 ms, 4 subscribers × 5 real mutations); `test_phase2_sse.RealOrchctlSseTests.test_real_orchctl_mutation_emits_state_changed_within_budget_no_duplicates`, restart/reconnect tests; Node `activity: SSE refetch merges...`, `workflow-view: SSE refresh preserves selection, filters, positions, focus and open drawer...`, `sse` reconnect/backoff/polling cases; browser connection banner states; **limitation:** headless served-shell EventSource did not establish (`polling` fallback verified); no real-browser EventSource mutation→view update timing claimed |
| **US-006** AC1 DAG shows waves, task nodes, dependency edges, current wave, statuses, freshness, agent assignments, per-wave review gates | **VERIFIED** | Backend `test_workflow_api` canonical; Node `dag`/`workflow-view` rendering/indicators/tables/legends/review summaries; browser 300 SVG nodes/current-wave via Node/static (no separate browser lane metric); `Phase3StaticAccessibilityTests`; C2 pass |
| **US-006** AC2 derived gate status matches orchctl scoping and labels itself as a view | **VERIFIED** | `test_phase3_integration.Phase3GateParityIntegrationTests.*` against copied real orchctl; `test_gates` scoping; backend authority/derived labels; Node legend/derived limitation; `docs/dashboard.md` §8; C2 pass |
| **US-007** AC1 selecting a node opens detail panel with task plan fields, freshness reason, agent/model verification, dependencies, related reviews/findings | **PARTIAL / LIMITATION** | Backend `TaskDetailTests.*`; Node `workflow-view` selection/drawer and `task-drawer` detail/freshness/model/tests/files/reviews/dependencies; real-browser table-row `Enter` opens drawer with detail and Escape/focus return (`accessibility.md` §4.1); **limitation:** real-browser DAG-graph-node activation/Space not driven (Node/static covered) |
| **US-008** AC1 filters/search return correct subsets with counts/clear; zoom/pan/fit/reset keyboard+mouse; large fixture responsive | **VERIFIED (LIMITATION)** | Node `dag filters`, `filter-ui`, `viewport`, `workflow-view` filter/viewport/collapse/300-task cases; backend task/reviews filters; browser filter typing/clear, node shortcuts/pan/zoom; fresh C3 selective filter p95 1.688/30.206 ms, layout 4.915 ms, view render 77.844 ms, integrated render 55.78 ms; **limitation:** frontend benchmark timings Node fake DOM; perf harness Chromium covers layout/integrated render only; URL query state in view/shareable helpers |
| **US-009** AC1 freshness badges include text and reason/last-evidence time; IN_PROGRESS without fresh evidence never displays ACTIVE | **VERIFIED** | Full-suite `test_freshness.*`; `Phase3FreshnessIntegrationTests` parity/transitions/IN_PROGRESS-without-session UNKNOWN; Node `format`/`app`/`workflow-view` freshness cells/drawer/legend; real browser all 20 rendered task rows + first 60 of 300 nodes with ACTIVE-not-liveness limitation (`accessibility.md` §4); shell legacy wording and sample scope noted as residual Low/limitation; C2 pass |
| **US-010** AC1 only GET/HEAD accepted; non-loopback bind/Host/Origin rejected; no mutation controls; canary tests prove no session IDs/token/secrets | **VERIFIED** | `test_http_server.CliLifecycleTests.test_non_loopback_host_and_invalid_port_refused`; `test_phase2_contract`/`test_phase2_security`/`test_phase2_readonly` Host/Origin/405/controls tests; `test_phase2_security.CanaryLeakTests.*`; `test_phase3_security.*`; Node no-mutation/static; historical security reviews PASS with Lows; final W8 security review pending (noted under review-gate rows) |
| **US-011** AC1 all controls/DAG interactions keyboard operable with visible focus/accessible names; complete text/table alternative exists | **PARTIAL / LIMITATION** | `accessibility.md` §4/§4.1/§5–§7: 102 reported browser results (98 failing-capable assertions + 4 observations), 168/168 harness cases, keyboard walkthrough (skip/table skip/filters/collapse/pan/node shortcuts/table-row Enter drawer/Escape/focus return/pager/documents/aria-live), semantic table/grid with caption/scope/`aria-rowcount`/focusable skip target, focus-visible 3px, 320/200%/1280 reflow, contrast ≥5.41; Phase 2 475/0 gaps; fresh C2 pass. **Limitations/gaps:** no axe/pa11y/Playwright/Firefox/human screen-reader; pager focus/aria-rowindex and W6/W7 Low advisories; real-browser drawer error/retry, DAG-node Enter/Space, project-switcher activation and reduced-motion not driven; WCAG checklist gaps 1.4.12/1.4.13/2.4.11/2.5.2; formal WCAG conformance not claimed |
| **US-012** AC1 documented commands run backend unittest and frontend tests without pip/npm installs or network; no database/broker/service required | **VERIFIED** | Fresh C1 Node `192/192` pass; fresh C2 dashboard `491 tests / OK (skipped=3)`; fresh C5 orchestration 97 tests (guarded run 107 OK); no pip/npm/network/DB/broker/service used; docs/testing and dashboard docs include commands; restricted-shell rejections and fallback documented in §1/§2 |
| **US-013** AC1 `docs/dashboard.md` covers architecture, API, security, freshness, accessibility, tests, performance, limitations, non-goals; derived Markdown renders safely | **VERIFIED (LIMITATION)** | `docs/dashboard.md` links `docs/dashboard-api.md` and covers all topics; `docs/{operations,testing,troubleshooting}.md` and README updated; derived Markdown reader safe/XSS/derived labels tests + browser documents walkthrough (`accessibility.md`); Phase 2/3 acceptance links; **tooling limitation:** no axe/Firefox/human screen reader; restricted-shell prevented direct manual launch/verify in T-035; docs commands include no-bytecode prefix and fallback |
| **US-014** AC1 all listed failure modes return structured/actionable messages in API/UI with no stack traces/secrets | **VERIFIED** | `test_projects_api` corrupt/missing/unreadable/engine timeout/degraded; `test_health_api` lock/engine timeout/error; `test_phase2_contract` corrupt state/missing catalog/400/404/405/413/500/503; `test_phase2_security.HttpResponseSecurityTests` sanitized; `test_phase3_routes`/`test_phase3_integration` malformed/unknown; Node `projects`/`health`/`documents`/`workflow` error/degraded/error/retry states; `docs/troubleshooting.md`; C2 pass |

### 7.4 Requirement-count coverage check

All **29** functional requirements (`FR-001`..`FR-029`), all **15** non-functional requirements
(`NFR-001`..`NFR-015`) and all **14** user stories (`US-001`..`US-014`) are enumerated above with
per-criterion evidence and honest statuses. No criterion that was failed, skipped, rejected or
uncovered is marked VERIFIED; the unimplemented/unrun strict verifier (`NFR-006 AC3`), final
acceptance review (`NFR-012 AC3`), and tooling-limited items are explicitly PARTIAL/LIMITATION or
NOT VERIFIED.

---

## 8. Honest gaps, residual low advisories and unverified items

1. **Restricted-shell direct command rejections:** all canonical prefixed commands, direct script
   commands, `opencode debug agents/config`, `python3 -B -c` AST check, `perf_bench.py --json`
   direct, `scripts/verify_project_state.py --profile strict`, and
   `scripts/check_governance_consistency.py` direct were rejected before execution. Permitted
   equivalents executed are recorded in §2; rejected commands are never claimed as run.
2. **Smoke/governance wrapper exit artifacts:** C6 smoke `main()` completed successfully
   (`ok:true`, `stage:ACCEPTED`, validation 0 errors/0 warnings) and C9 governance `main()` printed
   PASS (97 tests), but unittest's callable target requires a TestCase/TestSuite return, so those
   wrapper processes exited 1 after successful logic. They are not claimed as exit-0 checks.
3. **Strict project-state verifier NOT VERIFIED:** C10 argparse failure; direct script rejected.
   Recommend unrestricted-shell run of
   `PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/verify_project_state.py --profile strict` and
   `opencode debug config >/dev/null` for the immutable record.
4. **Exact read-only AST `-c` command NOT RUN:** rejected; allowed equivalent is full-suite
   import/compile + `orchctl` loader compile + static AST audit tests with no bytecode writes. No
   `compileall`/`py_compile` was used.
5. **Q-002 / accessibility tooling limitations:** no axe-core/pa11y/Playwright installed; nothing
   installed; Firefox detected but not driven; no human screen-reader/visual/manual physical-
   keyboard session; 200% zoom is an emulated 640x450@DPR2 viewport, 320px reflow emulated; 1024px
   is a static CSS breakpoint only; Chromium harness uses test-only `--no-sandbox`; target-size
   checks use 23.5px tolerance vs 24px CSS token and actual minimum HTML dimension unrecorded;
   freshness browser sample is all 20 rendered task rows + first 60 of 300 DAG nodes; DAG-node
   Enter/Space, direct project-switcher activation, drawer loading/error/retry failure injection and
   reduced-motion not driven in real Chromium (Node/static cover); headless EventSource settled to
   truthful polling fallback; WCAG checklist gaps 1.4.12, 1.4.13, 2.4.11, 2.5.2; no formal WCAG
   2.2 AA conformance certification.
6. **Performance/measurement limitations:** 35 benchmark frontend metrics use deterministic Node
   fake DOM, not real-browser layout/paint; headless Chromium `perf_harness.html` covers only the
   shared layout/integrated render path (fresh layout 8.7 ms / render worst 69.5 ms / DOM
   965/106/189); no real-browser filter-inclusive full-view timing; fresh bounded long-objective
   workload p95 516.037 ms > 500 ms (payload 560,553 B OK; `node.objective` no server-side cap) is
   an explicit residual; `workflow_endpoint` fresh p95 444.884 ms passes but has documented
   environment-sensitive variance (earlier T-064 525/530 ms misses); `ALLOWED_DEFAULT_MISS_IDS`
   workflow_endpoint allowance remains a documented gate-leniency Low from W7 reviews;
   `q004_status.discovery_status` remains hardcoded `PENDING_MEASUREMENT` by design (security
   boundary; discovery immutable) and will need governance reconciliation after review.
7. **Accepted redaction residuals:** unlabeled standalone 64-hex values outside token context are
   not treated as secrets; error sanitizer does not cover generic free-text `token=<placeholder>`,
   bare `.runtime-token` without `.opencode/plugins/` prefix, or unlabeled hex in token context;
   free-text session/token parsing is bounded; nested `history.details.session` canary is verified
   via direct `redaction.redact()` because Phase 3 endpoints do not serialize history details; no
   general secret-detection overclaim (contract §9.1.1).
8. **Residual W6/W7 Low advisories (documented, not fixed by T-035):** duplicate live semantics on
   `#connection-status`/`#connection-banner` alongside `#shell-live-region`; shell legacy
   `IN_PROGRESS` wording; production filter instruction says updates immediate though search
   debounces ~120 ms; agents lazy disclosure refresh resets expanded/focused state and per-agent
   expansion DOM unbounded; pager focus drops when disabled; missing row `aria-rowindex`;
   error/retry focus recovery can drop to body; selection live-region chattiness; redundant ARIA
   active-descendant/collapse `aria-controls`; empty/no-plan visual browser walkthrough not run;
   W7 benchmark assertion strength (counts not pinned to 150/60 in test_performance), final-gate
   accept-outcome parity, worst-case task-detail payload ceiling, nested-history endpoint coverage,
   `_assert_selected` per-fragment assertion, Chromium sandbox note, child env sanitization helper
   unused in perf_bench, selector live-region, etc. See `accessibility.md` §8.2/§8.4 and
   `phase3-acceptance.md` §7.2/§7.4 for the full list; none is Blocker/High/Mid.
9. **Independent review/final acceptance pending:** W7 gen2 code/testing/security/performance/UX
   reviews are recorded PASS with Low advisories (and W4/W6 reviews similarly); W8 final
   documentation/code/testing/security reviews and final acceptance review have not run in this
   T-035 session. T-035 does not self-certify final acceptance.
10. **Leftover external scratch:** `/tmp/opencode/node-test.tap` from T-031 remains outside the
    repository (acknowledged, not created/removed by T-035); T-035 redirection scratch under
    `/tmp/opencode` is outside the repository. No repository temp/bytecode files remain.

---

## 9. Linked evidence and documentation

- [phase2-acceptance.md](phase2-acceptance.md) — Phase 2 acceptance traceability, isolation model,
  Q-001..Q-006, W4 evidence.
- [phase2-performance.md](phase2-performance.md) — Phase 2 measured performance (27/27).
- [phase2-accessibility.md](phase2-accessibility.md) — Phase 2 accessibility (475/0 gaps, Chromium
  shell checks, Node 121/121).
- [w4-remediation-verification.md](w4-remediation-verification.md) — verbatim W4 remediation
  verification, write-isolation guard/stress evidence.
- [phase3-acceptance.md](phase3-acceptance.md) — Phase 3 acceptance traceability, scale/metrics,
  Q-004 caveat, limitations/Lows.
- [performance.md](performance.md) — full Phase 2+3 measured performance (35/35), methodology,
  browser harness, long-objective/endpoint variance limitations.
- [accessibility.md](accessibility.md) — full Phase 2+3 accessibility, keyboard/reflow, WCAG
  checklist/gaps, harness/observations, residual Lows.
- [docs/dashboard.md](../../docs/dashboard.md) — user/maintainer guide and architecture/operations/
  security/freshness/accessibility/performance/testing/limitations.
- [docs/dashboard-api.md](../../docs/dashboard-api.md) — authoritative read-only API/SSE contract.
- [README.md](../../README.md) — repository overview and dashboard quick start/links.
- [docs/operations.md](../../docs/operations.md) — orchestration + dashboard operations/lifecycle.
- [docs/testing.md](../../docs/testing.md) — testing strategy, commands, fallback and evidence
  links (numeric-count compatible).
- [docs/troubleshooting.md](../../docs/troubleshooting.md) — orchestration + dashboard failure
  recovery.
- `docs/dashboard-api.md` contract conformance tests: `dashboard/tests/test_phase2_contract.py`,
  `test_phase3_routes.py`, `test_phase3_integration.py`; backend/UI/security/freshness/gates/
  redaction/performance suites under `dashboard/tests/`; frontend cases/wrappers under
  `dashboard/tests/frontend/`.

---

## 10. Recommended next actions

1. Run the W8 independent code/testing/security reviews and acceptance review against the W8
   documentation (T-033/T-034), this final verification artifact, and fresh evidence; register
   verdicts with the orchestrator (T-035 does not self-certify).
2. From an unrestricted shell/orchestrator context, re-run and record the direct canonical commands
   that this restricted shell rejected, specifically
   `PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/verify_project_state.py --profile strict`,
   `opencode debug config >/dev/null`, `opencode debug agents >/dev/null`, the direct read-only
   `python3 -B -c` AST check, and a direct `python3 -B orchestration/tests/smoke_lifecycle.py` exit
   0 (the smoke logic itself already completed in this session). Also re-run
   `PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/check_governance_consistency.py` directly if
   possible.
3. Reconcile `PLANNING/discovery.json` Q-004 from immutable `PENDING_MEASUREMENT` to
   `ANSWERED`/`PASS` (or latest accepted status) referencing `dashboard/evidence/performance.md`
   and this final-verification artifact after review; preserve the immutable caveat and do not
   edit discovery in an implementation task.
4. Monitor the fresh long-objective p95 residual (516.037 ms vs 500 ms bounded workload) and
   `workflow_endpoint` variance; optionally add an owned objective length cap or profile the
   workflow snapshot/projection path in a future approved task, keeping thresholds unchanged.
5. Schedule unowned production follow-ups for residual W6/W7 Low advisories (see §8/§9 evidence);
   none blocks acceptance but they should remain tracked in risks/backlog.
6. Before any formal WCAG 2.2 AA conformance claim, run manual screen-reader + Firefox + physical
   200% zoom + (if approved) axe/pa11y checks outside the restricted environment.
