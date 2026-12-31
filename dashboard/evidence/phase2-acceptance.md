# Phase 2 Acceptance Evidence (T-022 / T-056 / T-058)

- **Tasks:** T-022 — original Phase 2 acceptance aggregation; T-056 — refreshed after W4 gen1
  remediation (T-053 fail-closed/snapshot/contract fixes, T-054 performance/secret-isolation fixes,
  T-055 views-c target-size and project freshness-note fixes); T-058 — final evidence
  reconciliation after W4 gen2 remediation (T-057 write-isolation guard, worker-flake fix,
  process-scoped bytecode cleanup and child-env allowlist; T-058 fresh verification runs)
- **Project:** `20261230-phase-2-phase-3-autonomous-orche`
- **Date:** 2026-12-31
- **Owner:** `integration-engineer`
- **Owned artifacts:** `dashboard/evidence/phase2-acceptance.md` (T-022/T-056/T-058),
  `dashboard/evidence/phase2-accessibility.md` (T-056/T-058 refresh; originally T-022B),
  `dashboard/evidence/w4-remediation-verification.md` (T-058 new stable verification artifact)
- **Overall classification:** **PHASE 2 EVIDENCE COMPLETE — ZERO DOCUMENTED TARGET-SIZE GAPS; READY
  FOR FRESH INDEPENDENT W4 RE-REVIEW GATES** (no self-certification of acceptance; W4 gen1 findings
  were remediated by T-053/T-054/T-055; W4 gen2 reviews were code/security/performance/ux-ui PASS
  with Lows and testing FAIL with two Mid findings that T-057 remediated and T-058 records fresh
  verification for; fresh independent W4 re-review remains required before any Phase 3 task starts;
  honest tooling limitations and remaining Low advisories are recorded below)

This artifact aggregates executed Phase 2 results, references the fresh T-054 performance evidence,
the T-053/T-055/T-056/T-057/T-058 accessibility/verification evidence, and enumerates Phase 2/
cross-cutting requirement traceability. It does **not** modify
`dashboard/evidence/phase2-performance.md`, any source/test/CSS file, or `.autonomous` project state
(T-058 modifies only its three owned evidence files). Phase 3-only requirements/features (workflow
DAG, task detail, reviews, large-graph workflow UI, final documentation, final full regression) are
explicitly deferred to W5–W8 and final verification T-035.

**Correction notice (supersedes prior inaccurate/overbroad read-boundary claims):** the earlier T-022
version of this file claimed that no real `.runtime-token`/secret/real project state was ever read.
That claim was inaccurate for the W4 tests as they then existed: `test_phase2_performance.py` hashed
the whole repository (including the real token) and `test_phase2_concurrency.py` fingerprinted the
real `.autonomous` tree. T-053/T-054 removed those whole-tree scans, T-057 added deterministic
in-process write-isolation guards and race-free snapshot hardening, and the corrected isolation model
is documented in §2.4 and §6. Precisely: **no real `.runtime-token`, secret/`.env`/key file, or real
`.autonomous` project state content is read, stat'ed or modified** by the current
performance/concurrency/http tests or their snapshot/guard helpers. The shared T-006 fixture builder
does read and copy only non-secret engine/agent/plugin/config source (`orchestration/*`,
`.opencode/agents/*.md`, `.opencode/plugins/model-lock.ts`, `opencode.json`) read-only into temporary
roots and writes synthetic canary tokens there; that sanctioned temp-root fixture copy is distinct
from prohibited real token/secret/real `.autonomous` reads.

---

## 1. Environment, tooling and preflight

Environment facts were collected read-only by `dashboard/tests/preflight.py` via `collect_preflight()` (the
direct CLI and env-prefixed `-B` forms were rejected by this restricted shell; see §2.1) and cross-checked
against the executed T-054/T-058 evidence.

| Item | Recorded value |
| --- | --- |
| Repository / CWD | `/home/dominik/orchestor` |
| Platform | Linux 6.12.116+deb13-amd64, x86_64, 4 CPUs |
| Python | CPython 3.13.5 (standard-library-only runtime) |
| Node.js | v24.24.0 (`major=24`; built-in `node:test` runner available; Q-001 ANSWERED) |
| Browsers (preflight) | `chromium` → Chromium 156.0.8078.159; `firefox` / `firefox-esr` → Mozilla Firefox 153.9.0esr |
| Accessibility scanners | none: `axe`/`pa11y` binaries absent; Python `playwright` and `axe_selenium_python` modules absent |
| Preflight safety flags | `read_only=true`, `installs_performed=false`, `network_used=false`, `writes_performed=false` |
| Contract baseline | `docs/dashboard-api.md` (contract version 1, API `v1`, dashboard `1.0.0`) |
| Temporary roots | `/tmp/opencode` / `tempfile.TemporaryDirectory`; cleaned on exit |

**Q-001 status:** **ANSWERED** — Node v24.24.0 is available; pure frontend cases ran via the built-in
`node:test` runner (121/121 pass in T-058, `duration_ms 1089.288342`). The zero-dependency restricted browser harness
(`dashboard/tests/frontend/run_browser_harness.py`, `browser_harness.html`, `testkit.mjs`) remains
available as the documented fallback and its tests passed.

**Q-002 status:** **ANSWERED — partial tool availability** — preinstalled Chromium 156.0.8078.159 and
Firefox/Firefox ESR 153.9.0esr exist, but no accessibility rule engine (`axe`/`pa11y`/Playwright) exists
and nothing was installed. T-022B/T-056/T-058 drove headless Chromium via stdlib CDP for real served-shell
checks across desktop 1280x900, 200%-zoom 640x450@DPR2 and 320px reflow; no axe rule scan, Firefox run,
or human screen-reader/visual session was performed. See `dashboard/evidence/phase2-accessibility.md`
§1/§9 and §5 below.

### 1.1 Fixtures, sizes and status distributions

Fixtures are deterministic temp-root fixtures built by T-006 (`dashboard/tests/fixtures.py`) with copied real
`orchestration/orchctl.py` prerequisites; they are validated with the real copied `orchctl validate`
(exit 0, `ok:true`, errors `[]`) and never modify repository state.

| Fixture | Projects | Tasks | Waves | Events | Reviews | Total state bytes | Max state bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Healthy (T-006) | 1 | 20 | 4 | 120 | — | — | — |
| 20-project aggregate (T-006,T-022A) | 20 | 395 | 39 | 2,513 | 217 | 2,332,040 | 1,563,604 |
| Large / `scale-300-project` (T-006,T-022A) | 1 | 300 | 20 | 2,000 | 65 | 1,563,604 | 1,563,604 |

Task status distribution:

| Fixture | COMPLETED | IN_PROGRESS | PENDING | FAILED | BLOCKED |
| --- | ---: | ---: | ---: | ---: | ---: |
| 20-project aggregate (395 tasks) | 305 | 20 | 30 | 20 | 20 |
| Large fixture (300 tasks) | 286 | 1 | 11 | 1 | 1 |

Wave status distribution:

| Fixture | ACCEPTED | IN_PROGRESS |
| --- | ---: | ---: |
| 20-project aggregate (39 waves) | 19 | 20 |
| Large fixture (20 waves) | 19 | 1 |

Canonical `dashboard/tests/fixtures/scale-300.json` matches the large fixture: 300 nodes, 20 waves,
299 task edges, 19 wave edges, 2,000 events; statuses COMPLETED=286, PENDING=11, IN_PROGRESS=1, FAILED=1,
BLOCKED=1. Large-fixture frontend payload sizes (T-022A; unchanged in fresh T-054 run): `/agents` 284,056 B;
`/documents` list 64,945 B (317 documents); selected `TASKS/T-001.md` 1,427 B.

---

## 2. Executed commands, exit codes and results

### 2.1 Canonical no-bytecode commands (restricted-shell rejections)

The canonical prefixed commands attempted in the current T-058 session were **rejected by the
restricted shell permission policy before execution**
(`{"error":{"type":"permission.rejected","message":"Permission denied: shell"}}`); they are **not**
claimed as run:

| Attempted command (T-058 actual attempts) | Outcome |
| --- | --- |
| `PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest dashboard.tests.test_fixtures.PreflightTests -v` | rejected (permission.rejected; not executed) |
| `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest dashboard.tests.test_fixtures.PreflightTests -v` | rejected (permission.rejected; not executed) |
| `python3 -B -m unittest dashboard.tests.test_fixtures.PreflightTests -v` | rejected (permission.rejected; not executed) |

Earlier T-056/T-022/T-022B attempts also recorded rejection of the prefixed full-suite,
accessibility wrapper/checks and preflight forms; those historical rejections remain accurately
recorded in prior evidence/result records and were not re-claimed as current runs. Fresh T-058 plain
commands and outputs are recorded below and verbatim in
`dashboard/evidence/w4-remediation-verification.md`.

### 2.2 Executed restricted-shell fallback commands (actual results)

All commands ran from `/home/dominik/orchestor`. The plain commands are the documented restricted-shell
fallback; T-057 hardened the owned test modules to process-scoped loaded-module mtime-gated
`__pycache__` cleanup at exit, and directory inspection after the runs confirmed no `__pycache__`,
`.pyc` or `.pyo` under `dashboard/` (including `dashboard/tests/fixtures/`,
`dashboard/tests/frontend/`, `dashboard/tests/frontend/cases/`, `dashboard/tests/frontend/node/`,
`dashboard/static/`). Older unmodified W1–W3 modules retain per-module cleanup helpers (recorded as
a Low advisory in §5).

| # | Command | Exit | Captured result / summary |
| --- | --- | ---: | --- |
| 1 | `python3 -m unittest discover -s dashboard/tests -t . -v` | **0** | `Ran 398 tests in 166.816s` / `OK` — full Phase 2 Python suite: backend unit/integration/contract/security/read-only/cache/SSE/concurrency/freshness/gates/redaction/fixtures/frontend-harness/performance tests plus the discovered 11-test `test_phase2_accessibility` wrapper; all 398 ok; complete verbatim stdout in `w4-remediation-verification.md` Appendix A |
| 2 | `node --test dashboard/tests/frontend/node/*.test.mjs` | **0** | `tests 121`, `pass 121`, `fail 0`, `cancelled 0`, `skipped 0`, `todo 0`, `duration_ms 1089.288342` — all eight Node wrappers (client-core, markdown, shell, sse-client, views-a, views-b, views-c, views-d) including T-054 bounded agents and T-055 views-a freshness / views-c target-size regressions |
| 3 | `python3 -m unittest dashboard.tests.test_phase2_accessibility -v` | **0** | `Ran 11 tests in 20.175s` / `OK`; `Phase 2 accessibility checks: PASS (475 passed, 0 failed, 0 gaps, 0 skipped, 475 total)`; 3 fail-closed collector/CLI tests + 8 inherited checks (`test_00`..`test_07` incl. T-057 bytecode-cleanup test); real Chromium CDP across desktop 1280x900, 200%-zoom 640x450@DPR2 and 320px reflow; `browser.served_shell_summary` each mode `pass=124 fail=0`; Node re-run 121/121 |
| 4 | `python3 -m unittest dashboard.tests.phase2_accessibility_checks -v` | **0** | `Ran 8 tests in 20.219s` / `OK`; `Phase 2 accessibility checks: PASS (475 passed, 0 failed, 0 gaps, 0 skipped, 475 total)`; zero target-size gaps after T-055 |
| 5 | `python3 -m unittest dashboard.tests.test_fixtures.PreflightTests -v` | **0** | `Ran 3 tests in 0.254s` / `OK` (`test_collect_preflight_structure_and_q_evidence`, `test_preflight_cli_exits_zero_and_writes_nothing`, `test_preflight_source_has_no_write_or_network_operations`) |
| 6 | `ls -la dashboard dashboard/tests dashboard/tests/frontend dashboard/tests/frontend/cases dashboard/tests/frontend/node dashboard/tests/fixtures dashboard/static dashboard/static/css dashboard/static/js dashboard/static/js/views dashboard/evidence` | **0** | Only expected source/test/evidence files listed; no `__pycache__`, `.pyc`, `.pyo` or temporary artifacts remain under `dashboard/` |
| 7 | `python3 -m unittest dashboard.tests.test_phase2_concurrency dashboard.tests.test_phase2_readonly dashboard.tests.test_http_server` (3 repeated stress runs; run 1 with `-v`) | **0** | `Ran 45 tests in 14.207s` / `OK`; `Ran 45 tests in 14.162s` / `OK`; `Ran 45 tests in 13.981s` / `OK` |
| 8 | `python3 -m unittest` with `test_slow_header_body_idle_and_nonreading_sse_timeout_evict_threads_return` repeated 20× | **0** | `Ran 20 tests in 21.329s` / `OK` (T-057 bounded `wait_until`, no intermittent baseline_workers failure) |

Notes:

- `test_phase2_performance.py` (10 tests) ran as part of command #1 and passed; it validates benchmark
  schema, metric coverage/ceilings, no eager `/api/health` state reads, activity caps, SSE/static/ETag/Node
  metrics, default-mode >=20 samples, fail-visible miss mitigation, temp-root/secret-free snapshot safety,
  and polling-interval alignment. The full fresh default benchmark report is owned by T-054
  (`dashboard/evidence/phase2-performance.md`); T-058 references that report and the full suite validates
  its committed default-mode configuration/metrics rather than claiming a new standalone benchmark run.
- The restricted shell rejected the canonical/prefixed forms attempted in T-058; no claim is made for
  rejected commands. Commands actually executed and their outputs are listed in §2.2, in the T-058 result
  JSON, and verbatim in `dashboard/evidence/w4-remediation-verification.md` (including the full-suite
  stdout/stderr Appendix A and repeated stress outputs). The T-058 full-suite value **398 tests in
  166.816s** supersedes the prior T-056 389-test / 165.943s / 165.977s figures consistently across all
  evidence files.

### 2.3 Referenced measurement evidence (fresh T-054 / T-053 / T-055 / T-057 / T-058)

- **Performance (T-054 fresh default run):** `dashboard/evidence/phase2-performance.md` — **27 metrics:
  27 pass, 0 miss, 0 unverified** (report timestamp `2026-12-31T11:57:07+00:00`, runtime 28,026.376 ms,
  mode default `quick_mode: false`). Default sample plan: 20 measured HTTP samples + 3 warmup; 20 samples
  per Markdown adversarial pattern (64 KiB and near-1 MiB aggregate n=60 each), activity iteration, view
  render (2 warmup) and SSE polling fallback; SSE propagation 5 real mutations x 4 subscribers = n=20;
  configured/harness/default polling interval all **2,000 ms**. Updated metrics: `agents_view_render_300_tasks`
  p95 **23.115 ms** (mean 14.928, max 23.433, n=20), max initial **653 DOM nodes** (cap
  `AGENTS_INITIAL_DOM_NODE_CAP=3000`), 29 collapsed disclosures, 0 initial usage cards, 300 profile + 289
  assigned task surfaces preserved in model and rendered lazily; `documents_view_render_300_tasks` p95
  21.352 ms; `/api/health` p95 1.968 ms (20 projects) / 1.596 ms (large) with zero eager state reads;
  activity limit=100 p95 60.922 ms (19,479 B) / limit=500 p95 125.706 ms (107,040 B); SSE state-change
  propagation p95 836.919 ms / max 836.940 ms (<2000 ms); SSE polling fallback p95 70.663 ms with 2,000 ms
  interval. The previous T-022A `agents_view_render_300_tasks` miss (p95 237.062 ms, 24,918 DOM nodes) is
  resolved without weakening thresholds.
- **Accessibility (T-053 fail-closed / T-055 views-c fix / T-056+T-058 refresh / T-057 cleanup+env):**
  `dashboard/evidence/phase2-accessibility.md` — **475 passed / 0 failed / 0 gaps / 0 skipped** (475
  checks) in both `test_phase2_accessibility` (**11 tests**, `Ran 11 tests in 20.175s`) and
  `phase2_accessibility_checks` (**8 tests**, `Ran 8 tests in 20.219s`); **121/121 Node cases**
  (`duration_ms 1089.288342`); real Chromium served-shell checks 124 pass / 0 fail in each of
  desktop1280, zoom200_640 and reflow320 plus 33 real CDP keyboard assertions; `.views-c .view-link`
  now >=24px (activity 33, documents 53, reader 54 target checks pass in every mode); fail-closed
  collector proves any GAP fails tests/CLI; T-057 added process-scoped bytecode-cleanup test (`test_07`)
  and minimal child env; remaining Q-002 tooling limitations and non-blocking Lows are documented.

### 2.4 Corrected read/isolation model (supersedes prior inaccurate/overbroad "no real reads" claim)

**Correction:** the prior T-022 acceptance text (and T-021 result assumption) stated that no real
`.runtime-token`/secret/real project state was read or modified. That statement was **inaccurate for the
W4 tests as they then existed** and is explicitly superseded here. The security review also noted the
T-056 wording was overbroad about `.opencode`: the precise boundary below distinguishes sanctioned
non-secret fixture copies from prohibited real secret/state reads:

- `test_phase2_performance.py` previously called `_fingerprint_repository(REPO_ROOT)` and hashed every
  repository file (including the real `.opencode/plugins/.runtime-token` and real `.autonomous` state).
  T-054 removed that whole-repository traversal. It now snapshots only a fixed allowlist of **stable,
  non-secret** dashboard paths (`dashboard/static/**`, `dashboard/config.py`,
  `dashboard/tests/{phase2_perf_bench.py,test_phase2_performance.py,fixtures.py,preflight.py,fixtures/scale-300.json}`,
  `dashboard/evidence/phase2-performance.md`) plus an isolated temp-root sentinel, supports `--temp-base`
  outside the repository, and verifies dashboard bytecode listings unchanged. `test_snapshot_never_reads_secret_or_mutable_roots`
  uses `Path.read_bytes`/`os.lstat` spies to prove no `.opencode`/`.autonomous`/token/secret path is opened
  or stat'ed; `DefaultModeBenchmarkTests.test_default_report_leaves_repository_and_temp_root_unchanged`
  verifies repository/temp-root containment.
- `test_phase2_concurrency.py` and `test_http_server.py` previously fingerprinted the whole real
  `.autonomous` tree. T-053 replaced that with `snapshot_stable_repository()` over a fixed non-secret
  production allowlist (`dashboard/config.py`, `http.py`, `paths.py`, `server.py`, `sse.py`, `store.py`,
  `tests/fixtures.py`) recording lstat/content/mode; T-057 added `RepositoryWriteGuard` in
  `test_phase2_concurrency.py`, `test_http_server.py` and `test_phase2_readonly.py` (process-wide audit
  hook blocking/recording write-capable `open`/`os.open` flags and `os.rename`/`replace`/`remove`/`unlink`/
  `rmdir`/`mkdir`/`chmod`/`chown`/`utime`/`truncate`/`symlink`/`link`/`shutil.rmtree`/`mknod` targeting the
  real repository outside allowed temp roots, with pure lexical `.autonomous`/`.opencode` checks and
  self-tests proving blocked writes create/modify nothing), made `fingerprint_tree()` REFUSE `REPO_ROOT`
  and any root under/containing it before resolve, broadened snapshot spies (`Path.read_bytes`/`read_text`/
  `open`, `builtins.open`, `io.open`, `os.lstat`/`stat`/`open`/`scandir`) with allowlist negative
  self-tests, and renamed tests to `test_temp_state_changes_sse_and_reads_leave_real_repository_write_free`
  and `test_real_repository_write_free_and_temp_isolation`. Fresh T-058 stress runs (3×45 tests OK;
  slow-client ×20 OK; full 398-test suite OK) pass with zero guard violations.
- Temp-root fixtures/server calls use injected `data_root`/`static_root`; fixtures copy real `orchctl`
  with a synthetic 0600 canary token in temp roots only. Canary/redaction tests use synthetic temp fixtures,
  never the real token. The real repository is inspected only through fixed non-secret dashboard
  source/config/fixture/evidence paths and directory listings. Precisely: **no real `.runtime-token`,
  secret/`.env`/key file, or real `.autonomous` project state content is read, stat'ed or modified by the
  performance/concurrency/http tests or snapshot/guard helpers**, and no mutable orchestration
  review/result/state tree is snapshotted (so concurrent lifecycle writes cannot race or fail those
  tests). The shared T-006 fixture builder does read and copy only sanctioned non-secret
  engine/agent/plugin/config source (`orchestration/*`, `.opencode/agents/*.md`,
  `.opencode/plugins/model-lock.ts`, `opencode.json`) read-only into temporary roots and writes synthetic
  tokens there; this temp-root fixture copy is distinct from prohibited real token/secret/real
  `.autonomous` reads.

---

## 3. Phase 2 / cross-cutting traceability matrix

Legend:

- **PASS** — executed Phase 2 test/case/evidence directly demonstrates the acceptance criterion.
- **PASS (doc gap)** — legacy marker retained only where an explicit tooling limitation applies; no
  target-size/performance acceptance gap remains (see §5).
- **PARTIAL → T-035** — Phase 2 portion covered; Phase 3-only portion explicitly deferred to W5–W8/T-035.
- **DEFERRED (T-035)** — Phase 3/final documentation or final regression only; not yet executed.
- **PENDING W4 REVIEW** — acceptance criterion is an independent review/verdict that implementers must not
  self-certify; W4 gen1 findings were remediated by T-053/T-054/T-055; W4 gen2 reviews were
  code/security/performance/ux-ui PASS (Lows only) and testing FAIL (two Mids + Lows) whose Mids were
  remediated by T-057 and whose evidence Lows are reconciled by T-058; fresh independent W4 re-review
  remains required before Phase 3.
- Python test references below use the prefix `dashboard.tests.` (e.g. `test_http_server.CliLifecycleTests...`
  = `dashboard.tests.test_http_server.CliLifecycleTests...`) and executed in the 398-test full suite (§2.2
  command #1). Node references are shared case/Node titles from `node --test dashboard/tests/frontend/node/*.test.mjs`
  (§2.2 command #2). Test names renamed by T-057 are referenced by their current names.

### 3.1 Functional requirements

#### FR-001 — Standalone loopback read-only server, `/api/health`, GET/HEAD only, no writes

| AC | Status | Evidence / deferral |
| --- | --- | --- |
| 1. Documented launch command on 127.0.0.1 configurable port; non-loopback bind refused | PASS | `test_http_server.CliLifecycleTests.test_no_project_flag_and_config_defaults`, `test_non_loopback_host_and_invalid_port_refused`, `test_busy_port_reports_sanitized_error`; `docs/dashboard-api.md` §2.1/§3.1 |
| 2. `GET /api/health` 200 JSON `ok=true`, `read_only=true`, version, project count; no paths/session/token/secret | PASS | `test_http_server.HttpRouteContractTests.test_phase2_json_endpoints_contract_and_no_writes`, `test_health_and_head_etag_behavior`; `test_phase2_contract.Phase2ContractHttpTests.test_every_phase2_json_route_get_head_envelope_cache_etag_and_304`; `test_phase2_security.CanaryLeakTests.test_canary_readable_token_no_leak_across_all_surfaces_and_logs`; `test_phase2_performance` no-eager-reads |
| 3. POST/PUT/PATCH/DELETE/other non-GET/HEAD → 405, no state change | PASS | `test_phase2_contract.Phase2ContractHttpTests.test_methods_405_allow_no_cors_and_no_state_change`; `test_phase2_security.TransportSecurityTests.test_mutating_methods_405_before_route_handling_no_state_change`; `test_phase2_readonly.ReadOnlyBoundaryTests.test_route_allowlist_mutating_methods_404_controls_and_no_writes` |
| 4. Before/after hash snapshot shows no file created/modified/deleted by read requests | PASS | `test_phase2_readonly.LockReadOnlyTests.test_readonly_snapshot_all_read_routes_with_absent_and_0444_lock`, `test_preexisting_lock_readonly_snapshot_all_routes_and_health_ok`; `test_http_server.HttpRouteContractTests.test_phase2_json_endpoints_contract_and_no_writes`, `test_real_repository_write_free_and_temp_isolation`; `test_paths_store.StoreTests.test_read_only_snapshot_without_preexisting_lock_creates_nothing`, `test_read_only_snapshot_with_preexisting_regular_lock_shares_readonly` |

#### FR-002 — `GET /api/projects` listing

| AC | Status | Evidence / deferral |
| --- | --- | --- |
| 1. Every readable regular `state.json` project included, deterministic documented order | PASS | `test_projects_api.ProjectsListingTests.test_healthy_listing_exact_fields_counts_readiness_order_and_envelope`; `test_paths_store.StoreTests.test_list_projects_deterministic_and_isolates_degraded_projects`; `docs/dashboard-api.md` §3.4/§6.2 (`project_id` ascending) |
| 2. Corrupt JSON/missing field/symlinked state flagged degraded without crash/hiding others | PASS | `test_projects_api.ProjectsListingTests.test_degraded_entries_are_isolated_and_symlink_project_dirs_skipped`, `test_unreadable_state_and_config_entries_are_isolated`; `test_paths_store.StoreTests.test_corrupt_config_and_missing_project_state_degrade_isolated`; `test_phase2_contract.Phase2ContractHttpTests.test_corrupt_state_project_returns_structured_503` |
| 3. Empty `.autonomous/projects` returns empty list `ok=true` + documented message | PASS | `test_projects_api.ProjectsListingTests.test_empty_projects_state_returns_documented_ok_payload`; `test_paths_store.StoreTests.test_list_projects_empty_and_safe_root_handling` |
| 4. No mutating orchestration call; no full session IDs/plugin_token_sha256/runtime token/absolute paths | PASS | `test_projects_api.ProjectsListingTests.test_listing_never_creates_adapter_or_spawns_orchctl`, `test_listing_redacts_and_bounds_title_and_idea_summary`; `test_phase2_security.CanaryLeakTests.test_canary_readable_token_no_leak_across_all_surfaces_and_logs` |

#### FR-003 — `GET /api/projects/{projectId}` detail

| AC | Status | Evidence / deferral |
| --- | --- | --- |
| 1. Valid project returns documented detail fields matching canonical `state.json`/`config.json` | PASS | `test_projects_api.ProjectDetailTests.test_detail_healthy_exact_fields_rollups_and_adapter_parity`, `test_detail_migrated_lock_reports_migration_count`; `test_phase2_contract.Phase2ContractHttpTests.test_every_phase2_json_route_get_head_envelope_cache_etag_and_304` |
| 2. Unknown/path-like/symlinked project ids → 404 without filesystem paths | PASS | `test_projects_api.ProjectDetailTests.test_unknown_path_like_and_symlinked_ids_return_404_without_paths`; `test_phase2_contract.Phase2ContractHttpTests.test_unknown_routes_404_and_unknown_project_404_and_invalid_ids_400`; `test_phase2_security.FilesystemBoundaryTests.test_symlinked_projects_state_documents_static_and_events_rejected` |
| 3. No raw `session_id`/`source_session_id`/`orchestrator_sessions`/`parent_session_id`/`child_session_id`/`plugin_token_sha256`/runtime token | PASS | `test_projects_api.ProjectDetailTests.test_detail_sorted_projections_capped_failures_gates_and_redaction_canaries`, `test_no_writes_and_no_direct_secret_or_file_access_in_modules`; `test_phase2_security.CanaryLeakTests.test_canary_readable_token_no_leak_across_all_surfaces_and_logs`; `test_redaction` suites |
| 4. No side effects; works without active OpenCode session | PASS | `test_projects_api.ProjectDetailTests.test_no_writes_and_no_direct_secret_or_file_access_in_modules`, `test_detail_model_lock_summary_and_next_actions_parity_with_copied_orchctl`; `test_phase2_readonly` snapshots; `test_orchctl_adapter` sanitized env/read-only tests |

#### FR-004 — `GET /api/projects/{projectId}/health` via read-only orchctl

| AC | Status | Evidence / deferral |
| --- | --- | --- |
| 1. Healthy 200 with `validation.ok=true`, `errors=[]`, warnings, model consistency, blocker/approval/finding summaries, next actions | PASS | `test_health_api.HealthHealthyTests.test_healthy_exact_fields_warnings_next_actions_freshness_cache_metadata`, `test_healthy_parity_with_real_copied_orchctl_no_session_required`; `test_health_api.HealthDegradedAndErrorTests.test_blockers_approvals_findings_freshness_next_actions_and_redaction` |
| 2. Validation errors surfaced without mutation; invalid state gives 200 degraded or documented 503 structured, no traceback | PASS | `test_health_api.HealthDegradedAndErrorTests.test_validation_errors_and_model_consistency_mismatch_return_200_degraded`, `test_engine_degraded_and_malformed_output_are_sanitized_503`; `test_phase2_security.HttpResponseSecurityTests.test_corrupt_state_engine_failure_stderr_path_traceback_sanitized`; `test_phase2_contract.Phase2ContractHttpTests.test_corrupt_state_project_returns_structured_503` |
| 3. Only read-only orchctl subcommands, fixed args, no shell, validated project id, timeout, no secret/env echo | PASS | `test_orchctl_adapter.AdapterStaticContractTests.test_only_validate_recover_status_allowed_and_fixed_argv`, `test_fixed_argv_sanitized_env_cwd_shell_false_and_deadline`; `test_phase2_security.AuditTests.*`; `test_health_api.HealthDegradedAndErrorTests.test_lock_missing_absent_0444_symlink_and_nonregular_no_spawn_or_write` |
| 4. Hung/failing orchctl times out within bound and returns structured degraded; repeated requests reuse cached result without unbounded spawns | PASS | `test_orchctl_adapter` timeout/cache/semaphore tests; `test_health_api.HealthDegradedAndErrorTests.test_timeout_errors_are_sanitized_and_never_cached_while_success_is_cached`; `test_health_api.HealthHealthyTests.test_health_cache_warm_reuse_and_revision_change_invalidates`; `test_health_cache.HealthCacheMetadataTests`, `HealthCacheConcurrencyTests.test_concurrent_multi_project_misses_obey_global_semaphore_and_reap_processes`; `phase2-performance.md` §Project health cache/spawn/semaphore/debounce |

#### FR-005 — `GET /api/projects/{projectId}/model-lock`

| AC | Status | Evidence / deferral |
| --- | --- | --- |
| 1. All canonical lock fields match `orchctl status`/model-consistency output | PASS | `test_model_lock_agents_delegations.ModelLockApiTests.test_healthy_contract_fields_parity_redaction_and_response`, `test_drift_fixtures_parity_migrations_and_open_violation`; `test_health_api` parity; `test_phase2_contract` endpoint contract |
| 2. Response states dispatch-level verification limitation, runtime coverage and review coverage clearly | PASS | Same backend tests; Node `model-lock: view model maps identity, consistency, coverage, migrations, violations and limitations`, `model-lock: renders identity, consistency, coverage, migrations, violations and redacts token/session values`; `phase2-accessibility.md` §8.1 (VERIFIED limitation static/browser) |
| 3. Migrations/violations/delegation evidence included with `ses_...` redacted; token path/contents/hash absent | PASS | `test_model_lock_agents_delegations.ModelLockApiTests.test_canary_redaction_omits_token_hash_path_and_session_ids`; `test_phase2_security.CanaryLeakTests.test_canary_readable_token_no_leak_across_all_surfaces_and_logs`; Node `views-b: malicious payloads stay inert text with no unsafe sinks or mutation controls` |
| 4. Unknown project → 404; missing lock → documented degraded/UNKNOWN without crash | PASS | `test_model_lock_agents_delegations.ModelLockApiTests.test_missing_lock_returns_degraded_unknown_structured_state`, `ErrorsAndStaticTests.test_unknown_invalid_secret_and_corrupt_project_errors_all_endpoints`; Node `model-lock: missing lock renders degraded UNKNOWN with limitations and no crash`; `phase2-accessibility.md` § browser model-lock view |

#### FR-006 — `GET /api/projects/{projectId}/agents`

| AC | Status | Evidence / deferral |
| --- | --- | --- |
| 1. All catalog agents + metadata; usage accurate against tasks/reviews/delegation checks/observations | PASS | `test_model_lock_agents_delegations.AgentsApiTests.test_catalog_mapping_all_29_agents_zero_usage_and_response`, `test_usage_joins_tasks_overrides_reviews_delegations_observations_activity`, `test_planner_roles_recovery_alternatives_and_canary_redaction`; Node `agents: view model maps 29-agent catalog, allowed delegates, zero-usage, overrides, verification and freshness` |
| 2. Profile vs override explicit with override reason | PASS | `test_model_lock_agents_delegations.AgentsApiTests.test_usage_joins_tasks_overrides_reviews_delegations_observations_activity`; Node `agents: renders catalog table/details, usage freshness per surface, verification qualification and redaction`; `docs/dashboard-api.md` §6.6 |
| 3. Session refs redacted; zero-usage agents appear with zero counts | PASS | `test_model_lock_agents_delegations.AgentsApiTests.test_catalog_mapping_all_29_agents_zero_usage_and_response`, `test_planner_roles_recovery_alternatives_and_canary_redaction`; `test_phase2_security` canary tests; Node agents cases |
| 4. Unknown project → 404; catalog unavailable → structured error, not partial fabricated list | PASS | `test_model_lock_agents_delegations.AgentsApiTests.test_missing_corrupt_and_malformed_catalog_return_structured_degraded`, `ErrorsAndStaticTests.test_unknown_invalid_secret_and_corrupt_project_errors_all_endpoints`; `test_phase2_contract.Phase2ContractHttpTests.test_missing_catalog_agents_returns_503_degraded_isolated`; `test_phase2_security.HttpResponseSecurityTests.test_unreadable_state_config_catalog_document_degraded_other_projects_work` |

#### FR-007 — `GET /api/projects/{projectId}/delegations`

| AC | Status | Evidence / deferral |
| --- | --- | --- |
| 1. Deterministic chronological order; parent/child opaque redacted labels | PASS | `test_model_lock_agents_delegations.DelegationsApiTests.test_healthy_flat_chronology_labels_tree_note_and_response`, `test_review_id_derivation_non_ses_labels_tree_cycles_and_ordering`; Node `delegations: view model maps flat list and tree with depth, associations, verification and redaction` |
| 2. Depth/agent/task/result/verification match canonical; explicit protocol-recorded parentage note | PASS | Same `DelegationsApiTests`; Node `delegations: renders flat list and nested tree, task/review links, protocol note and redaction`; `phase2-accessibility.md` §8.1 protocol parentage limitation |
| 3. Empty history → empty list `ok=true`; unknown project → 404 | PASS | `test_model_lock_agents_delegations.DelegationsApiTests.test_empty_delegations_and_missing_lock_return_empty_ok`, `ErrorsAndStaticTests.test_unknown_invalid_secret_and_corrupt_project_errors_all_endpoints`; Node `delegations: empty/loading/error/degraded states and mount refresh focus/state preservation` |
| 4. No full `ses_` id/runtime token/secret in any field | PASS | `test_model_lock_agents_delegations.DelegationsApiTests.test_delegations_canary_redaction_and_no_secret_paths`; `test_phase2_security` canary tests; `test_redaction`; Node `views-b: malicious payloads stay inert text with no unsafe sinks or mutation controls` |

#### FR-008 — `GET /api/projects/{projectId}/activity`

| AC | Status | Evidence / deferral |
| --- | --- | --- |
| 1. Events match `state.json.history` order/content after recursive redaction; pagination no duplicates/gaps | PASS | `test_activity_documents.ActivityLargeFixtureTests.test_2000_event_default_limit_and_limit_100_and_500_structure`, `test_before_edge_cursors`, `test_cursor_pagination_limit_500_has_no_duplicates_or_gaps`; `test_activity_documents.ActivityValidationAndRedactionTests.test_redaction_canaries_in_details_and_non_object_details`; Node `activity: API path bounds, cursor validation, view model, redaction and pagination merge/dedupe` |
| 2. `limit`/cursor bounds validated; invalid values → 400 structured | PASS | `test_activity_documents.ActivityValidationAndRedactionTests.test_invalid_limit_type_before_and_unknown_duplicate_params_400`; `test_phase2_contract.Phase2ContractHttpTests.test_activity_and_document_query_parameter_validation`, `test_activity_pagination_limits_order_and_no_duplicates_or_gaps` |
| 3. Large ≥2000-event fixture paginates within performance budget; no extra copies of full state | PASS | `test_activity_documents.ActivityLargeFixtureTests.*`; `test_activity_documents.ActivityValidationAndRedactionTests.test_activity_never_spawns_engine_or_uses_unowned_io`; `phase2-performance.md` fresh T-054 HTTP activity limit=100 p95 60.922 ms / 19,479 B ≤256 KiB; limit=500 p95 125.706 ms / 107,040 B ≤512 KiB |
| 4. No fabricated events; empty history → empty list `ok=true` | PASS | `test_activity_documents.ActivityValidationAndRedactionTests.test_empty_history_returns_empty_ok_payload_and_revision`, `test_activity_never_spawns_engine_or_uses_unowned_io`; Node `activity: mount loads, paginates with cursor, filters, preserves state and handles loading/error/degraded` |

#### FR-009 — `GET /api/projects/{projectId}/events` SSE stream

| AC | Status | Evidence / deferral |
| --- | --- | --- |
| 1. `text/event-stream`, no-cache/no-store + charset; non-GET/HEAD → 405 | PASS | `test_sse.ContractsAndFramingTests.test_headers_and_constants_match_contract`, `test_frame_formatting_and_field_sets`; `test_http_server.SseHttpIntegrationTests.test_sse_headers_head_no_subscription_cap_and_cleanup`; `test_phase2_contract.Phase2ContractHttpTests.test_head_events_no_subscription_and_sse_stream_headers`, `test_methods_405_allow_no_cors_and_no_state_change`; `test_phase2_security.TransportSecurityTests.test_mutating_methods_405_before_route_handling_no_state_change` |
| 2. Temp orchctl mutation produces `state_changed` <2 s; duplicate revisions not repeated | PASS | `test_phase2_sse.RealOrchctlSseTests.test_real_orchctl_mutation_emits_state_changed_within_budget_no_duplicates`; `test_phase2_sse.DirectAtomicReplacementTests.test_direct_atomic_replace_emits_one_event_and_suppresses_duplicate`; `test_sse.BrokerLifecycleTests.test_state_changed_only_on_revision_change_with_hints_history_and_sequence`; `phase2-performance.md` fresh T-054 SSE 4 subscribers / 5 real mutations max delivery 836.940 ms (p95 836.919 ms, <2000 ms) |
| 3. Heartbeats keep idle alive; disconnect removes subscription; capped connections → structured 503/refusal without leaked threads | PASS | `test_phase2_sse.RealOrchctlSseTests.test_idle_stream_heartbeat_comment_and_cleanup`, `test_connection_cap_32_structured_503_and_cleanup`; `test_phase2_readonly.SlowClientAndCapTests.test_slow_header_body_idle_and_nonreading_sse_timeout_evict_threads_return`; `test_sse.BrokerLifecycleTests.test_heartbeat_timing_state_change_resets_idle_and_no_duplicate_heartbeat`, `CapacityAndEvictionTests.*`, `SharedPollerTests.*`; `test_phase2_concurrency.WorkerAndShutdownTests.test_shutdown_releases_sse_pollers_workers_and_listening_socket` |
| 4. Payloads contain no full session IDs/tokens/hashes/absolute paths; no persistent event store | PASS | `test_sse.RealStoreIsolationAndSafetyTests.test_redaction_canary_frames_and_metadata_contain_no_sensitive_data`, `test_no_persistent_store_file_writes_or_forbidden_imports`; `test_phase2_security.CanaryLeakTests.*`; `test_phase2_sse.RealOrchctlSseTests.test_per_project_isolation_and_independent_sequences` |

#### FR-010 — `GET /api/projects/{projectId}/documents[/{docId}]`

| AC | Status | Evidence / deferral |
| --- | --- | --- |
| 1. Allowlisted existing documents served with correct content type, match on-disk artifact for stable revision; missing optional → 404 | PASS | `test_activity_documents.DocumentsHealthyFixtureTests.test_all_listed_documents_serve_with_content_type_derived_label_and_digest`, `test_documents_list_allowlist_entries_metadata_and_revision`, `test_missing_optional_and_task_documents_404`; `test_phase2_contract.Phase2ContractHttpTests.test_documents_list_get_allowlist_multi_segment_and_size_cap_isolated`; `phase2-performance.md` documents view payload; Node `documents: renders safe Markdown (XSS inert, no external resources), derived label, revision and accessible keyboard list` |
| 2. Traversal/encoded/absolute/unlisted/symlink/arbitrary `TASKS` rejected without reading outside allowlist | PASS | `test_activity_documents.DocumentsValidationAndHardeningTests.test_traversal_encoded_nul_backslash_absolute_duplicate_and_unknown_rejected`, `test_symlink_document_directory_and_project_rejected_or_excluded`, `test_arbitrary_task_files_not_listed_and_unlisted_valid_task_404_without_file`; `test_phase2_security.FilesystemBoundaryTests.test_traversal_encoded_nul_backslash_duplicate_slash_and_cross_project`, `test_symlinked_projects_state_documents_static_and_events_rejected`; `test_phase2_contract` documents isolation |
| 3. Over cap → structured error; never serves raw `state.json`, review/result JSON, `.env`, token files or source code | PASS | `test_activity_documents.DocumentsValidationAndHardeningTests.test_document_size_cap_413_and_sanitized_error`, `test_raw_state_json_secret_token_and_source_never_served_or_leaked`, `test_invalid_utf8_document_is_sanitized_unreadable_503_without_partial_content`, `test_permission_denied_document_is_structured_sanitized_error`; `test_phase2_security.AuditTests.*` |
| 4. Markdown labeled derived; never authoritative for structured endpoints | PASS | `test_activity_documents.DocumentsHealthyFixtureTests.test_all_listed_documents_serve_with_content_type_derived_label_and_digest`; `docs/dashboard-api.md` §1.1/§6.9/§6.10; Node `documents: ... derived label, revision ...`; `phase2-accessibility.md` §5.2 reader derived limitation/revision visible |

#### FR-011 — Safe Markdown and untrusted state text rendering

| AC | Status | Evidence / deferral |
| --- | --- | --- |
| 1. `<script>`, event-handler attrs, `javascript:`/`data:` URLs, raw HTML, iframes, malicious state titles/findings render inert | PASS | Node `markdown: raw HTML, script, iframe and event handler attributes are inert`; `markdown: rejects dangerous and obfuscated URL schemes for links and images`; `markdown: malicious state titles, findings and review fields stay escaped`; `markdown: DOM rendering uses text nodes and validated attributes only`; `views-a: malicious titles, ideas and field values stay inert text with no injection`; `views-b: malicious payloads stay inert text with no unsafe sinks or mutation controls`; `activity: renders newest-first timeline, connection banner, filters, load-more and inert malicious details`; `documents: renders safe Markdown (XSS inert, no external resources)...`; `phase2-accessibility.md` §4.1 |
| 2. Markdown renders headings/lists/code/emphasis/tables/safe links; raw HTML not live DOM | PASS | Node `markdown: renders headings, lists, code, emphasis, tables and safe links`; `markdown: allows only safe same-origin, fragment and http(s) external links`; `markdown: handles empty/invalid link destinations and escaped pipes safely`; `markdown: token renderer re-validates hostile token objects`; `markdown: heading offset maps h1-h3 below reader heading...`; `views-d: document reader headings are monotonic...` |
| 3. Document view loads no external resources; CSP blocks inline/third-party script | PASS | Node `markdown source uses no unsafe HTML sink or eval`; `shell: index.html is CSP-compliant with same-origin assets, landmarks and no mutation controls`; `shell: static assets contain no inline scripts/styles/handlers, external URLs or unsafe DOM sinks`; `test_phase2_security.TransportSecurityTests.test_csp_security_headers_all_response_types_and_static_shell_audit`; `phase2-accessibility.md` real-browser resources same-origin 18 entries / 0 foreign, no external script/link/img |
| 4. Automated tests cover payload classes above + state-field escaping in project overview, task detail, activity, review views | PARTIAL → T-035 | Phase 2 overview/activity/documents/agents/delegations/model-lock payload and escaping cases executed (above + `views-b` static/no unsafe sinks + `documents` XSS cases). Task detail/review views are Phase 3; their escaping/XSS cases are deferred to T-028/T-029/T-031 and final T-035 |

#### FR-015 — Frontend shell, navigation, read-only/local indicators, states, same-origin assets

| AC | Status | Evidence / deferral |
| --- | --- | --- |
| 1. Each documented view renders from its API with loading/empty/structured-error states without blank page | PASS | Node `projects: mount loads API, supports empty/error/degraded, retry and focus-preserving refresh`; `project: mount handles loading, invalid id, degraded errors, retry and refresh focus/error retention`; `health: mount handles loading, degraded error, refresh indicator, refetch update and focus`; `model-lock: mount handles loading, refresh focus/state preservation, degraded errors and retry`; `agents: loading, empty, degraded/error states and mount refresh focus/state preservation`; `delegations: empty/loading/error/degraded states and mount refresh focus/state preservation`; `activity: mount loads... handles loading/error/degraded`; `documents: mount loads list/select/content... handles unknown/error states`; `app: state panels render accessible loading/empty/error/unavailable/disconnected states`; `phase2-accessibility.md` §5 served-shell checks all eight Phase 2 views |
| 2. Visible read-only badge + localhost-only notice; no mutation buttons/forms/action controls | PASS | Node `shell: index.html is CSP-compliant... no mutation controls`, `shell: no mutation controls exist in HTML, CSS or JS`; `views-a: only safe retry/refetch controls exist with no mutation controls or external links`; `views-b: malicious payloads stay inert text with no unsafe sinks or mutation controls`; `views-c: exports stylesheet loaders, CSS is scoped/accessible and static assets are external/sink free`; `phase2-accessibility.md` §4.1/§5.2 browser read-only/localhost badges, no form/input/select/textarea |
| 3. Navigation keyboard operable with visible focus, semantic landmarks/headings; same-origin only, no external network requests | PASS | Node `shell: index.html... landmarks`, `app: project switcher renders 20 keyboard-operable links with aria-current...`, `app: project tabs and breadcrumb include aria-current...`; `router` cases; `phase2-accessibility.md` §5/§6 real CDP keyboard walkthrough (33 checks across all eight Phase 2 views, first Tab skip link, no trap `max_repeat=0`, `:focus-visible` solid 3px), resources same-origin 18/0 foreign, landmarks/headings per view |
| 4. Unknown project/unreachable API shows accessible error + recovery hint, not unhandled exception | PASS | Node `app: unknown or missing project shows accessible error and recovery without mounting view`; `app: invalid route hash renders accessible unknown route recovery`; `app: empty project list and API failure render accessible empty/error states`; view mount invalid/degraded/error cases; `phase2-accessibility.md` §6 shell/skip-link recovery |

#### FR-016 — Live SSE updates, reconnection, fallback, preserved view state

| AC | Status | Evidence / deferral |
| --- | --- | --- |
| 1. State mutation in temp project updates activity/workflow within 2s without reload or losing view | PARTIAL → T-035 | Phase 2 activity/server: `test_phase2_sse.RealOrchctlSseTests.test_real_orchctl_mutation_emits_state_changed_within_budget_no_duplicates`; `phase2-performance.md` fresh T-054 SSE max delivery 836.940 ms (<2000 ms) across 4 subscribers/5 real mutations; Node `activity: SSE refetch merges newest page without duplicates and announces coalesced updates`; `app: preserves project/view/filters/selection/focus across SSE refresh updates`. Workflow view update is Phase 3 deferred to T-027/T-028/T-029/T-030 and T-035. Note: no real-browser end-to-end mutation→DOM timing measurement (see §5). |
| 2. Disconnect/restore shows connection state change, refetches canonical data, avoids duplicate activity entries | PASS | Node `sse-client: exposes connected/reconnecting/disconnected transitions and polite status hooks`; `sse: refetches on reconnect, server epoch restart and revision changes`; `sse: suppresses duplicate sequences, stale epochs and duplicate revisions`; `app: connection state updates persistent status, truthful idle default and distinct polling banner`; `app: non-Activity views never show false disconnected warnings and Activity -> Documents updates header/banner truthfully`; `activity: SSE refetch merges newest page without duplicates...`; `test_phase2_sse.RealOrchctlSseTests.test_restart_epoch_reset_connected_and_refetch_semantics`, `test_reconnect_last_event_id_same_instance_skip_no_replay`; `phase2-accessibility.md` §5.2 browser connection banner states |
| 3. SSE updates do not steal focus, reset filters, or close task detail; aria-live status indicates update/connection | PARTIAL → T-035 | Phase 2: Node `state: revision-aware refresh dedupes and preserves selection/focus/filters`, `state: aria-live queue suppresses initial spam and coalesces refresh bursts`, `state: aria-live queue announces connection changes once and bounds bursts`; `app: shell live region coalesces/throttles announcements, suppresses initial load and announces connection changes once`; `app: preserves project/view/filters/selection/focus across SSE refresh updates`; `activity: routes announcements through shell queue, renders no duplicate live region/banner, skips non-history refresh and publishes idle on unmount`; `phase2-accessibility.md` §5.2 real browser aria-live/polite/initial-empty/refresh announcement/dropped=0. Phase 3 task detail panel/focus preservation deferred to T-027/T-028/T-031/T-035. |
| 4. Reconnect bounded/backed off; UI remains usable when SSE unsupported or endpoint errors | PASS | Node `sse-client: bounded backoff uses retry guidance and stops after max attempts`; `sse: falls back to bounded polling when EventSource is unsupported`; `sse: errors start polling fallback while bounded reconnect still runs`; `sse: stop cleans up listeners, timers and callbacks without duplicate application`; `sse: coalesces rapid state_changed bursts into one refetch`; `phase2-performance.md` fresh T-054 SSE polling fallback p95 70.663 ms (<250 ms) with configured/harness/default 2,000 ms interval; browser polling banner exact message verified |

#### FR-017 — Nine-state deterministic session freshness taxonomy

| AC | Status | Evidence / deferral |
| --- | --- | --- |
| 1. Deterministic unit tests produce all nine states incl. IN_PROGRESS ACTIVE/IDLE/STALE/UNKNOWN under injected clocks | PASS | `test_freshness.StateMatrixTests.test_all_nine_states_and_trigger_matrix`; `ModelAndViolationTests.test_in_progress_never_active_without_session_clean_model_or_fresh_evidence`; `BoundaryAndClockTests.test_injected_clock_changes_state_without_wall_clock`; `FixtureIntegrationTests.test_healthy_fixture_matrix_evidence_and_summary` |
| 2. IN_PROGRESS without session id or fresh evidence never ACTIVE | PASS | `test_freshness.ModelAndViolationTests.test_in_progress_never_active_without_session_clean_model_or_fresh_evidence`; `FixtureIntegrationTests.test_empty_delegations_variant_in_progress_missing_session`; `StateMatrixTests.test_all_nine_states_and_trigger_matrix`; `WaitingAndPrecedenceTests.test_unknown_and_precedence_matrix` |
| 3. Boundary tests at active/stale TTL deterministic; invalid/missing timestamps → UNKNOWN with clear reason | PASS | `test_freshness.BoundaryAndClockTests.test_ttl_boundaries_are_deterministic_default`, `test_custom_thresholds_boundaries_and_reporting`; `EvidenceSourceTests.test_missing_and_all_invalid_timestamps_yield_unknown`, `test_evidence_timestamp_is_max_across_all_five_sources`; `GateInterplayTests.test_completed_task_missing_wave_is_unknown`, `test_summary_precomputes_gate_scopes_once` |
| 4. API and UI expose state + reason + last-evidence timestamp with text/icon cues, not color alone; ACTIVE means fresh evidence not proven liveness | PASS | API: `test_projects_api`, `test_health_api`, `test_model_lock_agents_delegations` freshness fields; Node `format: freshness helper renders all nine states with reason, evidence and limitation`; `app: freshness surface renders all nine states with reason, evidence and limitation`; `views-a`/`views-b` freshness row cases (`Summary evaluated at:`, `No evidence timestamp`, limitation adjacency); `phase2-accessibility.md` §4.1/§5.2/§8.1 (freshness rows in overview 9, projects 6, health 9, agents 11 initial bounded rows with full data on expansion; icon/ARIA/text; ACTIVE-not-liveness limitation adjacent) |

#### FR-023 — Read-only boundary in code and UI

| AC | Status | Evidence / deferral |
| --- | --- | --- |
| 1. Route inventory/tests prove no mutating orchestration subcommand/state save/file write/control action reachable from server or frontend | PASS | `test_phase2_readonly.ReadOnlyBoundaryTests.test_route_allowlist_mutating_methods_404_controls_and_no_writes`; `test_orchctl_adapter.AdapterStaticContractTests.test_only_validate_recover_status_allowed_and_fixed_argv`; `test_http_server.RouteRegistryTests.test_route_specs_phase2_allowlist_and_phase_filtered_views`; `test_phase2_contract.Phase2ContractRegistryTests.test_documented_phase2_contract_matches_runtime_registry_subset`; Node `shell: no mutation controls exist in HTML, CSS or JS`; `phase2-accessibility.md` §4.1 no form/input/select/textarea/submit, no mutation action labels, no control API paths/storage/cookie |
| 2. Every mutating HTTP method on every API/static route → 405; unknown routes → 404 no state change | PASS | `test_phase2_contract.Phase2ContractHttpTests.test_methods_405_allow_no_cors_and_no_state_change`, `test_unknown_routes_404_and_unknown_project_404_and_invalid_ids_400`; `test_phase2_security.TransportSecurityTests.test_mutating_methods_405_before_route_handling_no_state_change`; `test_http_server.HttpTransportSecurityTests.*`; `test_phase2_readonly` |
| 3. Static inspection shows no shell invocation with user-controlled args and no `state.json`/derived Markdown writes | PASS | `test_phase2_security.AuditTests.test_static_ast_audit_no_token_secret_io_stat_or_opencode_content_read`; `test_activity_documents.DocumentsValidationAndHardeningTests.test_static_ast_no_direct_io_write_process_or_secret_literals`; `test_projects_api.ProjectDetailTests.test_no_writes_and_no_direct_secret_or_file_access_in_modules`; `test_model_lock_agents_delegations.ErrorsAndStaticTests.test_static_no_secret_io_and_no_duplicated_consistency_logic`; `test_sse.RealStoreIsolationAndSafetyTests.test_no_persistent_store_file_writes_or_forbidden_imports`; `test_orchctl_adapter.AdapterStaticContractTests.*`; `test_phase2_readonly` route/writes/no-shell tests |
| 4. Security review confirms dashboard cannot alter state/approvals/model lock/worktrees/policy | PASS / PENDING FRESH W4 RE-REVIEW | W4 gen2 security review **PASS** (Lows only: overbroad read-boundary wording, accessibility bytecode cleanup, child env, performance spy coverage). T-053/T-054/T-057 remediated whole-repo/real-`.autonomous` snapshots and added deterministic in-process `RepositoryWriteGuard`, guard self-tests, `fingerprint_tree()` REPO_ROOT refusal, broadened spies and zero-violation assertions (§2.4); T-058 corrected read-boundary wording. Fresh independent W4 re-review after T-057/T-058 and T-035 final acceptance verify review evidence; no self-certification. |

#### FR-024 — Structured API error/degraded handling

| AC | Status | Evidence / deferral |
| --- | --- | --- |
| 1. Malformed project ids/query values/oversized requests/missing resources/unsupported methods → documented structured errors with correct status codes | PASS | `test_phase2_contract.Phase2ContractHttpTests.test_unknown_routes_404_and_unknown_project_404_and_invalid_ids_400`, `test_http_bounds_content_type_and_malformed_request_handling`, `test_activity_and_document_query_parameter_validation`, `test_methods_405_allow_no_cors_and_no_state_change`, `test_injected_500_internal_error_is_sanitized`; `test_http_server.HttpTransportSecurityTests.test_request_limits_malformed_targets_and_content_type`; `test_phase2_security` |
| 2. Corrupt state/config/catalog or engine timeout → documented degraded response; server continues serving other projects | PASS | `test_health_api.HealthDegradedAndErrorTests.test_engine_degraded_and_malformed_output_are_sanitized_503`, `test_timeout_errors_are_sanitized_and_never_cached_while_success_is_cached`; `test_projects_api.ProjectDetailTests.test_corrupt_unreadable_and_missing_state_errors_are_structured`; `test_phase2_security.HttpResponseSecurityTests.test_unreadable_state_config_catalog_document_degraded_other_projects_work`; `test_phase2_contract` corrupt state / missing catalog; `test_phase2_security.HttpResponseSecurityTests.test_corrupt_state_engine_failure_stderr_path_traceback_sanitized` |
| 3. Error responses and logs contain no stack traces/absolute paths/full session IDs/runtime token/secrets; canary tests assert absence | PASS | `test_phase2_security.CanaryLeakTests.test_canary_readable_token_no_leak_across_all_surfaces_and_logs`, `test_canary_session_and_control_sequences_in_path_query_never_logged`; `test_phase2_security.HttpResponseSecurityTests.test_injected_handler_exception_sanitized_500_envelope_and_logs`; `test_http_server.HttpLimitsAndErrorsTests.test_injected_500_and_dashboard_error_envelopes_and_logs_sanitized`; `test_redaction` (including `ErrorsSessionSanitizationTests`); `test_frontend_harness.HarnessServerTests.test_log_sanitizer_redacts_canaries_controls_and_queries` |
| 4. Clean SIGINT/SIGTERM shutdown without listener threads/partial writes/persistent files | PASS | `test_phase2_concurrency.SignalShutdownTests.test_install_signal_handlers_sigint_sigterm_and_non_main_thread`, `test_run_server_clean_shutdown_on_sigint_and_sigterm`; `test_phase2_concurrency.WorkerAndShutdownTests.test_shutdown_releases_sse_pollers_workers_and_listening_socket`; `test_http_server.CliLifecycleTests.test_graceful_shutdown_helper_and_signal_handler`; `test_phase2_readonly` no-write snapshots |

#### FR-025 — Filesystem and project boundary protection

| AC | Status | Evidence / deferral |
| --- | --- | --- |
| 1. Negative tests cover raw/percent-encoded traversal, absolute, backslash, NUL, duplicate slash, unknown ids, symlinked project/state/documents/static; all rejected safely | PASS | `test_phase2_security.FilesystemBoundaryTests.test_traversal_encoded_nul_backslash_duplicate_slash_and_cross_project`, `test_symlinked_projects_state_documents_static_and_events_rejected`; `test_paths_store.PathValidationTests.*`; `test_activity_documents.DocumentsValidationAndHardeningTests.*`; `test_http_server.HttpTransportSecurityTests.test_static_serving_mime_symlink_traversal_and_cache`; `test_phase2_contract.Phase2ContractHttpTests.test_unknown_routes_404_and_unknown_project_404_and_invalid_ids_400`; `test_frontend_harness.HarnessServerTests.test_negative_paths_reject_traversal_symlink_secret_and_listing`, `test_raw_nul_and_control_byte_paths_rejected` |
| 2. Cross-project access test confirms endpoints and SSE streams only return data for requested canonical project id | PASS | `test_phase2_security.FilesystemBoundaryTests.test_traversal_encoded_nul_backslash_duplicate_slash_and_cross_project`; `test_phase2_readonly.ReadOnlyBoundaryTests.test_cross_project_symlink_and_traversal_rejection`; `test_sse.RealStoreIsolationAndSafetyTests.test_project_isolation_sequences_reads_and_revisions_with_real_store`; `test_phase2_sse.RealOrchctlSseTests.test_per_project_isolation_and_independent_sequences` |
| 3. Project listing never follows symlinked entries; static file serving rejects paths outside static root and directory listings | PASS | `test_projects_api.ProjectsListingTests.test_degraded_entries_are_isolated_and_symlink_project_dirs_skipped`; `test_paths_store.StoreTests.test_list_projects_deterministic_and_isolates_degraded_projects`; `test_http_server.HttpTransportSecurityTests.test_static_serving_mime_symlink_traversal_and_cache`; `test_phase2_contract.Phase2ContractHttpTests.test_static_routes_cache_mime_etag_304_head_and_never_stale`; `test_frontend_harness.HarnessServerTests.test_negative_paths_reject_traversal_symlink_secret_and_listing` |
| 4. Canonical path containment rechecked after resolution; no test can read outside allowed root | PASS | `test_paths_store.PathValidationTests.test_relative_path_rejects_traversal_encoding_and_malformed_paths`, `test_symlink_components_and_state_files_rejected`, `test_safe_read_rejects_secret_and_content_paths_before_open`; `test_paths_store.StoreTests.test_list_projects_empty_and_safe_root_handling`; `test_phase2_security.AuditTests.*` static/instrumented audit; `test_activity_documents` static AST; `docs/dashboard-api.md` §1.2/§9 (O_NOFOLLOW/fstat + residual TOCTOU boundary) |

#### FR-026 — Secret, runtime token and session-ID protection

| AC | Status | Evidence / deferral |
| --- | --- | --- |
| 1. Canary fixtures (full `ses_...` in state locations + canary runtime token) produce responses/SSE/pages/logs without canary; only redacted labels | PASS | `test_phase2_security.CanaryLeakTests.test_canary_readable_token_no_leak_across_all_surfaces_and_logs`, `test_canary_session_and_control_sequences_in_path_query_never_logged`; `test_redaction.RedactionSafetyTests.test_canary_absence_across_structured_text_and_markdown_boundaries`; redaction canary tests in `test_projects_api`, `test_health_api`, `test_model_lock_agents_delegations`, `test_activity_documents`, `test_sse`; Node `views-a`/`views-b`/`views-c` malicious/redaction cases |
| 2. No endpoint reads/returns runtime-token file; permissions-set canary token shows no access and no token hash/path in output | PASS | `test_phase2_security.AuditTests.test_instrumented_server_never_opens_reads_or_stats_token_secret_or_opencode_contents`, `test_paths_helpers_reject_secret_token_and_opencode_content_before_io`, `test_static_ast_audit_no_token_secret_io_stat_or_opencode_content_read`, `test_symlinked_fingerprint_inputs_rejected_before_spawn`; `test_orchctl_adapter.AdapterStaticContractTests.*` token/secret non-access tests; `test_health_api`/`test_projects_api` canary redaction tests |
| 3. Server never reads `.env`/secret/key paths and does not resolve arbitrary repo files; `state.json` not exposed verbatim via any route | PASS | `test_phase2_security.AuditTests.*`; `test_phase2_security.FilesystemBoundaryTests.*`; `test_activity_documents.DocumentsValidationAndHardeningTests.test_raw_state_json_secret_token_and_source_never_served_or_leaked`; `test_paths_store.PathValidationTests.test_secret_env_and_token_paths_rejected`, `test_safe_read_rejects_secret_and_content_paths_before_open`; `test_phase2_security.HttpResponseSecurityTests.*` |
| 4. Redaction unit tests cover nested objects, lists, strings, history details, findings, failures, migrations, violations, Markdown documents | PASS | `test_redaction.RedactionStructureTests.test_session_prefix_redacted_in_nested_objects_lists_and_strings`, `test_history_details_session_and_nested_event_shapes`, `test_observations_delegations_tasks_reviews_migrations_violations_findings_failures`, `test_all_session_like_keys_redact_ses_and_non_ses_values`, `test_token_value_hash_path_fields_omitted_entirely`; `RedactionTextTests.test_markdown_redacts_sessions_tokens_and_absolute_paths_preserving_structure`; `RedactionLongLinePerformanceTests.*`; `ErrorsSessionSanitizationTests.*`; accepted residual documented `docs/dashboard-api.md` §9.1.1 |

#### FR-027 — Local HTTP server hardening

| AC | Status | Evidence / deferral |
| --- | --- | --- |
| 1. Loopback-only binding; non-loopback refused; foreign Host/cross-origin Origin rejected without serving data | PASS | `test_http_server.CliLifecycleTests.test_non_loopback_host_and_invalid_port_refused`; `test_http_server.HttpTransportSecurityTests.test_host_and_origin_validation`; `test_phase2_contract.Phase2ContractHttpTests.test_host_and_origin_validation_403`; `test_phase2_security.TransportSecurityTests.test_host_and_origin_validation_edge_cases`; `test_phase2_readonly.SlowClientAndCapTests.test_host_origin_csp_and_security_headers_on_read_routes`; `test_frontend_harness.HarnessServerTests.test_host_validation_loopback_only`, `test_origin_validation_same_origin_only` |
| 2. Documented security headers + CSP; no CORS allow-origin; inline script absent frontend | PASS | `test_phase2_security.TransportSecurityTests.test_csp_security_headers_all_response_types_and_static_shell_audit`; `test_phase2_contract.Phase2ContractHttpTests.test_every_phase2_json_route_get_head_envelope_cache_etag_and_304`, `test_methods_405_allow_no_cors_and_no_state_change`; `test_phase2_readonly.SlowClientAndCapTests.test_host_origin_csp_and_security_headers_on_read_routes`; `test_sse.ContractsAndFramingTests.test_headers_and_constants_match_contract`; Node `shell: index.html is CSP-compliant...`, `shell: static assets contain no inline scripts/styles/handlers...`; `phase2-accessibility.md` §4.1 no inline script/style/event handlers/external URLs |
| 3. No directory listings; oversized headers/bodies and unsupported content types rejected safely | PASS | `test_http_server.HttpTransportSecurityTests.test_request_limits_malformed_targets_and_content_type`, `test_static_serving_mime_symlink_traversal_and_cache`; `test_phase2_contract.Phase2ContractHttpTests.test_http_bounds_content_type_and_malformed_request_handling`; `test_phase2_security` HTTP bounds; `test_frontend_harness.HarnessServerTests.test_negative_paths_reject_traversal_symlink_secret_and_listing` |
| 4. Security review verifies localhost/DNS-rebinding protections and no authentication bypass/fabrication | PASS / PENDING FRESH W4 RE-REVIEW | W4 gen2 security review **PASS** (Lows only, no Blocker/High/Mid); T-035 final acceptance verifies review record. Automated Host/Origin/CSP/no-auth evidence above supports the review; W4 gen1 findings were remediated by T-053/T-054 and T-057 guard/snapshot hardening; fresh independent W4 re-review after T-057/T-058 remains required. |

#### FR-028 — Stable read-only API contract

| AC | Status | Evidence / deferral |
| --- | --- | --- |
| 1. API contract document lists routes/methods/parameters/envelopes/status codes/pagination/revision; contract tests verify implementation | PASS | `docs/dashboard-api.md` (T-005); `test_phase2_contract.Phase2ContractRegistryTests.test_documented_phase2_contract_matches_runtime_registry_subset`, `test_phase2_subset_stays_green_when_phase3_routes_register`, `test_registry_rejects_extra_phase2_route_and_non_get_head_method`, `test_parameter_cell_parser_rejects_drift_and_unknown_forms` (T-053 parses parameter cell for every Phase 2 route/document allowlist and rejects injected query drift on 9 routes incl. `/api/health` and `/api/projects`); `Phase2ContractHttpTests.test_every_phase2_json_route_get_head_envelope_cache_etag_and_304`, `test_every_documented_route_parameter_validation` |
| 2. Deterministic ordering, UTC ISO timestamps; revision changes with state and stable when unchanged | PASS | `test_phase2_contract.Phase2ContractHttpTests.test_revision_stability_change_and_etag_never_stale`, `test_every_phase2_json_route_get_head_envelope_cache_etag_and_304`; `test_paths_store.StoreTests.test_revision_stable_and_changes_with_content`; ordering tests in `test_projects_api`, `test_model_lock_agents_delegations`, `test_activity_documents`, `test_gates`, `test_gate`/freshness; `docs/dashboard-api.md` §3.3/§3.4 |
| 3. No-store/cache prevents stale API data after mutation; static caching does not cache API responses | PASS | `test_phase2_contract.Phase2ContractHttpTests.test_every_phase2_json_route_get_head_envelope_cache_etag_and_304`, `test_static_routes_cache_mime_etag_304_head_and_never_stale`, `test_revision_stability_change_and_etag_never_stale`; `test_http_server.HttpRouteContractTests.test_api_etag_changes_after_state_change_never_stale`, `test_health_and_head_etag_behavior`; `phase2-performance.md` static/JSON ETag overhead pass; `docs/dashboard-api.md` §3.2/§3.3 |
| 4. Unknown parameters do not silently allow path/method escape; documented limits enforced | PASS | `test_phase2_contract.Phase2ContractHttpTests.test_every_documented_route_parameter_validation`, `test_activity_and_document_query_parameter_validation`, `test_http_bounds_content_type_and_malformed_request_handling`, `test_methods_405_allow_no_cors_and_no_state_change`; T-053 validates all 13 routes for unknown/duplicate query rejection, documented params missing/invalid/duplicate, all 9 project-scoped invalid/missing ids, docId/assetPath; `test_activity_documents.DocumentsValidationAndHardeningTests.test_query_params_rejected_and_revision_changes_with_state`, `test_invalid_limit_type_before_and_unknown_duplicate_params_400`; `test_http_server.HttpTransportSecurityTests.test_request_limits_malformed_targets_and_content_type`; `docs/dashboard-api.md` §2.11/§5.3 |

---

### 3.2 Non-functional requirements (NFR-001..NFR-015)

| Requirement / AC | Status | Evidence / deferral |
| --- | --- | --- |
| **NFR-001 AC1** — Negative tests cover traversal, symlink, cross-project, foreign Host/Origin, mutating methods, XSS payloads, canary secrets/session IDs, forbidden orchctl commands | PASS | `test_phase2_security.*`, `test_phase2_readonly.*`, `test_phase2_contract.*`, `test_paths_store.PathValidationTests.*`, `test_orchctl_adapter.AdapterStaticContractTests.*`, `test_redaction.*`; Node XSS cases (`markdown`, `views-a`, `views-b`, `views-c`); `test_phase2_security.CanaryLeakTests.*`; `test_phase2_contract.test_methods_405_allow_no_cors_and_no_state_change`; `test_phase2_security.TransportSecurityTests.test_host_and_origin_validation_edge_cases` |
| **NFR-001 AC2** — Independent security review no Blocker/High/Mid findings | PASS / PENDING FRESH W4 RE-REVIEW | W4 gen2 security review **PASS** with Lows only; W4 gen1 read-boundary/isolation findings remediated by T-053/T-054 and T-057 guard/self-tests/spy hardening (§2.4); T-058 corrects read-boundary wording; fresh independent W4 re-review after T-057/T-058 remains required; final acceptance T-035 verifies review evidence |
| **NFR-001 AC3** — Security headers on HTML/API/SSE responses; no third-party origin contacted by served frontend | PASS | `test_phase2_security.TransportSecurityTests.test_csp_security_headers_all_response_types_and_static_shell_audit`; `test_phase2_readonly.SlowClientAndCapTests.test_host_origin_csp_and_security_headers_on_read_routes`; `test_sse.ContractsAndFramingTests.test_headers_and_constants_match_contract`; Node shell static no external URLs; `phase2-accessibility.md` real-browser same-origin 18 resources / 0 foreign |
| **NFR-002 AC1** — Tests exercise missing project, invalid JSON, unreadable files, symlinked state, engine timeout/error, client disconnect; server remains available structured | PASS | `test_phase2_security.HttpResponseSecurityTests.test_unreadable_state_config_catalog_document_degraded_other_projects_work`, `test_corrupt_state_engine_failure_stderr_path_traceback_sanitized`; `test_health_api.HealthDegradedAndErrorTests.*`; `test_projects_api.ProjectDetailTests.test_corrupt_unreadable_and_missing_state_errors_are_structured`; `test_phase2_readonly.SlowClientAndCapTests.test_slow_header_body_idle_and_nonreading_sse_timeout_evict_threads_return`; `test_phase2_contract` corrupt state; `test_paths_store.StoreTests.test_corrupt_config_and_missing_project_state_degrade_isolated` |
| **NFR-002 AC2** — No read path calls state save/exclusive lock/temp file/modifies `.autonomous`; hash snapshots confirm | PASS | `test_phase2_readonly.LockReadOnlyTests.test_readonly_snapshot_all_read_routes_with_absent_and_0444_lock`, `test_preexisting_lock_readonly_snapshot_all_routes_and_health_ok`, `test_absent_and_0444_lock_health_degraded_zero_spawn_no_writes`; `test_phase2_concurrency.RealRepositoryIsolationTests.test_temp_state_changes_sse_and_reads_leave_real_repository_write_free`, `test_stable_snapshot_never_reads_secret_or_mutable_roots`; `test_http_server.HttpRouteContractTests.test_phase2_json_endpoints_contract_and_no_writes`, `test_real_repository_write_free_and_temp_isolation`, `test_stable_snapshot_never_reads_secret_or_mutable_roots`; `test_projects_api.ProjectDetailTests.test_no_writes_and_no_direct_secret_or_file_access_in_modules`; `test_phase2_performance.Phase2PerformanceBenchmarkTests.test_benchmark_leaves_repository_file_hashes_unchanged`, `test_snapshot_never_reads_secret_or_mutable_roots`, `DefaultModeBenchmarkTests.test_default_report_leaves_repository_and_temp_root_unchanged`; fixed stable non-secret allowlisted dashboard snapshots + temp-root sentinels + T-057 deterministic in-process `RepositoryWriteGuard` (zero violations; self-tests prove blocked repo writes create/modify nothing; `fingerprint_tree()` refuses `REPO_ROOT`/real `.autonomous`/`.opencode`) only; no real `.runtime-token`/secret/`.env`/key or real `.autonomous` project state content read/stat'ed/modified, while sanctioned non-secret fixture copies into temp roots are documented (§2.4) |
| **NFR-002 AC3** — SSE clients receive heartbeats and reconnect after restart without duplicate event application in UI | PASS | `test_phase2_sse.RealOrchctlSseTests.test_idle_stream_heartbeat_comment_and_cleanup`, `test_restart_epoch_reset_connected_and_refetch_semantics`, `test_reconnect_last_event_id_same_instance_skip_no_replay`; `test_sse.BrokerLifecycleTests.*`; Node `sse: refetches on reconnect, server epoch restart and revision changes`, `sse: suppresses duplicate sequences, stale epochs and duplicate revisions`; `activity: SSE refetch merges newest page without duplicates...` |
| **NFR-003 AC1** — Benchmarks measure listed endpoints/layout on generated fixtures; record environment/command/results evidence | PARTIAL → T-035 | Phase 2 endpoints/health/activity/SSE/static-ETag/frontend budgets measured by fresh T-054 default run in `phase2-performance.md` (27 metrics, **27 pass, 0 miss, 0 unverified**; timestamp 2026-12-31T11:57:07+00:00, runtime 28,026.376 ms; >=20 samples per budget; agents p95 23.115 ms, max 653 initial DOM nodes; configured/harness/default SSE poll interval 2,000 ms); validated by `test_phase2_performance` (10 tests in full 398-test suite). Phase 3 workflow API p95 <500 ms, 300-node layout <150 ms, initial graph render <3 s are Phase 3 and deferred to T-030/T-031/T-035. |
| **NFR-003 AC2** — No endpoint blocks other requests for validation/streaming; concurrent request smoke succeeds | PASS | `test_phase2_concurrency.AtomicSnapshotConcurrencyTests.test_concurrent_api_and_sse_observe_only_complete_atomic_snapshots`; `test_phase2_concurrency.WorkerAndShutdownTests.test_worker_cap_saturation_releases_workers_and_connection_cap`; `test_health_cache.HealthCacheConcurrencyTests.test_concurrent_multi_project_misses_obey_global_semaphore_and_reap_processes`; `test_phase2_readonly.SlowClientAndCapTests.test_connection_worker_cap_returns_structured_503_and_recovers`; `test_sse.SharedPollerTests.*`; `test_http_server.HttpLimitsAndErrorsTests.test_worker_cap_and_slow_client_timeouts`; `phase2-performance.md` concurrent clients/semaphore/SSE |
| **NFR-003 AC3** — Any measured miss reported honestly with mitigation; does not silently weaken correctness/redaction | PASS | Fresh T-054 default run reports **no miss** (27/27 pass, 0 miss, 0 unverified); prior `agents_view_render_300_tasks` miss (p95 237.062 ms, 24,918 DOM nodes) was resolved by T-054's bounded lazy disclosures to p95 23.115 ms and max 653 initial DOM nodes without weakening any threshold. `test_phase2_performance` (10 tests) validates fail-visible miss/mitigation schema, default >=20 samples, payload ceilings and secret-free snapshots; full 398-test suite (incl. redaction/security) passes |
| **NFR-004 AC1** — Generated-scale fixtures exercised with configured limits enforced (pagination max, doc cap, SSE cap) | PASS | `test_fixtures.LargeFixtureAndScaleJsonTests.*`, `TwentyProjectsTests.*`; `test_activity_documents.ActivityLargeFixtureTests.*`, `DocumentsValidationAndHardeningTests.test_document_size_cap_413_and_sanitized_error`; `test_phase2_contract` pagination/doc cap; `test_sse.CapacityAndEvictionTests.test_connection_cap_32_structured_503_and_per_project_isolation`; `test_phase2_sse.RealOrchctlSseTests.test_connection_cap_32_structured_503_and_cleanup`; `test_phase2_performance` payload/limit checks; `phase2-performance.md` fixtures |
| **NFR-004 AC2** — 300-task/20-wave fixture usable under filtering/selection/collapse/zoom; activity paging bounded pages | PARTIAL → T-035 | Phase 2: activity paging bounded and view caps verified (`test_activity_documents.ActivityLargeFixtureTests.*`; Node `activity: documents concrete caps...`, `activity: 2000-event multi-page retains/renders within caps incrementally...`; `phase2-performance.md` activity retained max 1000, rendered/DOM 200; fresh T-054 documents render p95 21.352 ms pass; agents render p95 **23.115 ms** pass with bounded 29 collapsed disclosures / max **653 initial DOM nodes** (<3000 cap) and full 300 profile + 289 assigned task surfaces available on expansion; Node views-b bounded lazy 580-task-surface case passes). Workflow filtering/selection/collapse/zoom usability on the 300-task fixture is Phase 3 deferred to T-025/T-027/T-028/T-030 and T-035. |
| **NFR-004 AC3** — No second database/queue/broker/persistent index; scaling in-process read-only | PASS | `test_sse.RealStoreIsolationAndSafetyTests.test_no_persistent_store_file_writes_or_forbidden_imports`; `test_phase2_security.AuditTests.*`; `test_phase2_readonly` no-write snapshots; `test_frontend_harness.FrontendStaticAndNodeTests.test_fixture_loader_and_testkit_are_zero_dependency_and_allowlisted`; `phase2-performance.md` in-memory shared poller/cache; docs/dashboard-api.md §1.1 |
| **NFR-005 AC1** — Documented keyboard walkthrough covers project selection, navigation, filters, DAG node activation, drawer close, zoom/pan/fit, SSE status, document reading | PARTIAL → T-035 | Phase 2 covered by `phase2-accessibility.md` §6 real CDP keyboard walkthrough across all eight Phase 2 screens (33 keyboard assertions): skip link first/Enter focuses main, project switcher/tabs/breadcrumb, activity filters/load-more, SSE connection status/banner states, documents selection/reader (`tabindex=0`), bounded agents disclosures, 7–24 distinct stops, `max_repeat=0`, no traps; Shift+Tab reverses. Phase 3 DAG node activation, drawer close, zoom/pan/fit keyboard walkthrough is deferred to T-027/T-028/T-031/T-035. |
| **NFR-005 AC2** — Automated accessibility checks if pre-installed; otherwise documented manual WCAG 2.2 AA checklist with evidence covering focus/contrast/reflow/non-color/target size/screen-reader landmarks, gaps recorded | PASS | Q-002: axe/pa11y/Playwright absent; no installs. T-058 fresh run: static checks + **121 Node cases** (`duration_ms 1089.288342`) + Chromium CDP served-shell checks (desktop1280/zoom200_640/reflow320; **124 assertions/mode pass, 0 fail**, plus **33 real keyboard assertions**; contrast min 5.23:1, focus 6.41/6.70/6.12:1; landmarks/reflow/non-color/ARIA/connection banners/aria-live) report **475 passed / 0 failed / 0 gaps / 0 skipped**, including `test_phase2_accessibility` **11 tests** (`Ran 11 tests in 20.175s`) and `phase2_accessibility_checks` **8 tests** (`Ran 8 tests in 20.219s`) with fail-closed collector tests and T-057 `test_07`. T-055 `.view-link` >=24px fix verified by static CSS check + real browser target checks (activity 33, documents 53, reader 54 per mode); zero documented target-size gaps. Tooling limitations (no axe/Firefox/human screen reader, no Chromium agents-disclosure expansion) remain explicitly documented in `phase2-accessibility.md` §1/§8.4/§9. |
| **NFR-005 AC3** — DAG complete accessible text/table alternative; every state/freshness/review-gate indicator has textual/icon/aria label in addition to color | PARTIAL → T-035 | Phase 2: shared status legend (28 key/group pairs: 9 freshness, 6 task, 4 gate, 4 context, 5 connection) with icon+text+description; all nine freshness states and phase-2 freshness/status/gate indicators rendered with text+icon+role/aria and non-color cues verified in `phase2-accessibility.md` §4.1/§5.2/§8.1 and Node `format`/`app`/`views-a`/`views-b` cases. Phase 3 DAG complete accessible table/text alternative is deferred to T-025/T-027/T-028/T-031/T-035. |
| **NFR-005 AC4** — Independent UX review finds no Blocker/High/Mid accessibility findings | PASS / PENDING FRESH W4 RE-REVIEW | W4 gen2 ux-ui review **PASS** with Lows only (duplicate connection live semantics, Q-002 tooling/agents-disclosure browser-expansion limitations, agents disclosure state/focus reset on refresh, evidence typo/timing). W4 gen1 blocking Mid (views-c `.view-link` target size) and Lows (fail-open gap handling, project freshness wording) were remediated by T-055/T-053 and verified by fresh T-058 zero-gap checks (475/0/0); typo/timing fixed by T-058. Fresh independent W4 re-review after T-057/T-058 and final T-035 verify review evidence; remaining Lows documented in `phase2-accessibility.md` §8.4. |
| **NFR-006 AC1** — Code review confirms module separation, no copy of orchctl mutation logic, documented interfaces, no protected-path edits | PASS / PENDING FRESH W4 RE-REVIEW | Module separation and interfaces documented in `docs/dashboard-api.md` §§1–2, T-001..T-013/T-022A/T-022B/T-053..T-057 results and traceability matrix; static tests (`test_phase2_security.AuditTests.*`, `test_phase2_readonly`, `test_projects_api` no-write, `test_model_lock_agents_delegations.ErrorsAndStaticTests.test_static_no_secret_io_and_no_duplicated_consistency_logic`, `test_freshness.StaticContractTests.test_freshness_module_imports_gates_and_has_no_io_or_wall_clock`, `test_gates` purity) support module boundaries; Phase 2/W4-remediation results show changes confined to dashboard/**, docs/dashboard-api.md and owned evidence/result paths (no protected/orchestration/plugin/config changes). W4 gen2 code review **PASS** with Lows only; W4 gen1 code findings were remediated (T-053/T-054/T-056/T-057); fresh independent W4 re-review after T-057/T-058 remains required (not self-certified). |
| **NFR-006 AC2** — Freshness, gate summarization and redaction are pure/testable functions; constants/thresholds centralized and documented | PASS | `test_freshness.StaticContractTests.test_freshness_module_imports_gates_and_has_no_io_or_wall_clock`; `test_gates.GateScopingTests.test_review_gate_summary_dispatcher_and_purity`; `test_redaction.RedactionSafetyTests.test_functions_are_deterministic_and_pure`, `test_module_has_no_file_io_subprocess_or_environment_access`; `test_paths_store.ConfigTests.test_numeric_limits_budgets_timeouts_and_allowlists_exposed`, `test_dashboard_config_injectable_seam_and_validation`; `docs/dashboard-api.md` §2 constants sourced from `dashboard/config.py`; `phase2-performance.md` retained budgets/traceability |
| **NFR-006 AC3** — Full existing orchestration test suite, smoke lifecycle and governance consistency checks remain unaffected and pass | DEFERRED (T-035) | Not re-run by T-022/T-056/T-058 in the restricted shell (plain orchestration unittest could create unowned bytecode; governance scripts require controlled no-bytecode invocation). No protected/orchestration/plugin/config files were modified by Phase 2/W4-remediation task results; final W8/T-035 regression owns this executed verification. Refer to PLAN.md `regression_tests` canonical commands and W8 completion criteria. |
| **NFR-007 AC1** — Backend unittest suite covers all API endpoints, redaction, path/symlink/cross-project, read-only boundary, method rejection, Host/Origin/CSP, SSE lifecycle/reconnect, all nine freshness states, gate scoping, corrupt data, large fixture | PASS | Full suite command #1: **398/398 OK** (`Ran 398 tests in 166.816s`); modules `test_paths_store`, `test_redaction`, `test_gates`, `test_freshness`, `test_orchctl_adapter`, `test_projects_api`, `test_health_api`, `test_model_lock_agents_delegations`, `test_activity_documents`, `test_sse`, `test_http_server`, `test_frontend_harness`, `test_phase2_contract`, `test_phase2_security`, `test_phase2_readonly`, `test_phase2_sse`, `test_phase2_concurrency`, `test_health_cache`, `test_fixtures`, `test_phase2_performance`, `test_phase2_accessibility` all passed; full verbatim output in `w4-remediation-verification.md` Appendix A |
| **NFR-007 AC2** — Frontend tests cover state transforms/layout/filters/safe Markdown/escaping, runnable by documented command; fallback browser harness documented if Node unavailable | PARTIAL → T-035 | Phase 2: Node command #2 **121/121 pass** across eight wrappers (client-core state/dom/format/api/styles, markdown escaping/safe render, shell/routes/router, sse-client, views-a/b/c/d, activity pagination/filter/dedupe/caps, bounded lazy agents disclosures, documents safe Markdown, views-a freshness note and views-c `.view-link` target-size regressions); accessibility module re-runs Node 121/121; restricted browser harness exists and `test_frontend_harness` tests pass; Q-001 Node available. Phase 3 pure layout/filter/DAG cases are deferred to T-025/T-026/T-027/T-029/T-035. |
| **NFR-007 AC3** — Test evidence records exact commands, exit codes, summaries, fixture sizes; tests don't write real state or require secrets | PASS | This artifact §1–§2/§2.4 (exact commands/exit codes/summaries/version/fixtures/status distributions + corrected read-boundary model) plus `phase2-performance.md` and `phase2-accessibility.md`; temp-only fixtures (`test_fixtures.EngineAndHealthyFixtureTests.test_fixture_build_and_real_validate_do_not_modify_repository_files`, `test_fixtures.LargeFixture...`); `test_phase2_readonly` snapshots; `test_phase2_performance` does not hash the real repository and uses fixed stable non-secret allowlisted dashboard snapshots + temp-root sentinel + read/lstat spy (`test_snapshot_never_reads_secret_or_mutable_roots`); `test_phase2_concurrency`/`test_http_server` fixed non-secret allowlist snapshot + spy tests; canary tokens only synthetic temp fixtures (`test_phase2_security`); T-057 `RepositoryWriteGuard` zero-violation writes isolation + guard self-tests and broadened read/stat spies; no real `.runtime-token`/secret/`.env`/key or real `.autonomous` project state content read/stat'ed/modified; sanctioned non-secret fixture source copies into temp roots documented in §2.4 |
| **NFR-008 AC1** — Clean run uses only `python3` and a browser; no pip/npm install or network at runtime | PASS | Python stdlib runtime (T-001..T-013/T-022A results; full suite stdlib unittest); no `package.json`/npm/third-party dependency in repository; Node only optional built-in test runner; preflight `installs_performed=false`, `network_used=false`, `read_only=true`; `docs/dashboard-api.md` §2/§13; static assets same-origin |
| **NFR-008 AC2** — Static assets self-contained and work offline; no third-party origin referenced by HTML/CSS/JS | PASS | Node `shell: static assets contain no inline scripts/styles/handlers, external URLs or unsafe DOM sinks`; `views-a: ... CSS is scoped, accessible and external-free`; `views-b: ... CSS is scoped, accessible and external-free`; `views-c: ... CSS is scoped/accessible and static assets are external/sink free`; `test_phase2_security.TransportSecurityTests.test_csp_security_headers_all_response_types_and_static_shell_audit`; `phase2-accessibility.md` §5 browser same-origin 18 entries / 0 foreign |
| **NFR-008 AC3** — Backend syntax/compile checks and frontend static-import checks pass under documented environment | PASS | Full suite imports/executes all dashboard Python modules and includes static AST audits (`test_phase2_security.AuditTests.test_static_ast_audit...`, `test_activity_documents...test_static_ast_no_direct_io...`); `test_frontend_harness.FrontendStaticAndNodeTests.test_node_syntax_checks_when_available` passed (Node `--check` over static modules/cases/wrappers); Node wrappers import modules. Note explicit standalone ast.parse shell command and `-B` compile forms were rejected/not run by T-056/T-058 (same restricted-shell limitation as T-022); final T-035 runs canonical no-bytecode AST check. |
| **NFR-009 AC1** — Network trace/source inspection shows only same-origin local requests and no external calls/telemetry | PASS | Node static no external URLs/storage/credentials (`sse-client source uses no storage, credentials, eval or unsafe HTML sinks`, `shell: static assets...`); `phase2-accessibility.md` §5 real browser resources same-origin 18/0 foreign, no external script/link/img; `test_phase2_security.TransportSecurityTests.test_csp_security_headers_all_response_types_and_static_shell_audit`; `docs/dashboard-api.md` §2.8 CSP `default-src 'self'` |
| **NFR-009 AC2** — No new files/config/cache written under repository by normal operation; redaction happens server-side before JSON/SSE/HTML/error output | PASS | `test_phase2_readonly.LockReadOnlyTests.*` and `ReadOnlyBoundaryTests.*` hash snapshots; `test_phase2_concurrency.RealRepositoryIsolationTests.test_temp_state_changes_sse_and_reads_leave_real_repository_write_free`, `test_stable_snapshot_never_reads_secret_or_mutable_roots`; `test_http_server.HttpRouteContractTests.test_phase2_json_endpoints_contract_and_no_writes`, `test_stable_snapshot_never_reads_secret_or_mutable_roots`; `test_phase2_performance.Phase2PerformanceBenchmarkTests.test_benchmark_leaves_repository_file_hashes_unchanged`, `test_snapshot_never_reads_secret_or_mutable_roots`, `DefaultModeBenchmarkTests.test_default_report_leaves_repository_and_temp_root_unchanged`; fixed stable non-secret allowlisted snapshot + temp-root sentinel + T-057 in-process write-guard zero-violation isolation (§2.4); redaction boundary tests (`test_redaction`, `test_phase2_security.CanaryLeakTests`) |
| **NFR-009 AC3** — Canary tests confirm full session IDs/runtime token/hash/secrets never reach HTTP payloads, logs or client storage | PASS | `test_phase2_security.CanaryLeakTests.*`, `test_phase2_security.AuditTests.*`; `test_redaction.RedactionSafetyTests.test_canary_absence...` + structure/text tests; `test_phase2_security.HttpResponseSecurityTests` sanitized logs/envelopes; Node `sse-client source uses no storage...`, views redaction/escaping cases |
| **NFR-010 AC1** — Startup/stop behavior and port-in-use handling tested or documented smoke evidence; shutdown closes listener/stream threads cleanly | PASS | `test_http_server.CliLifecycleTests.test_busy_port_reports_sanitized_error`, `test_graceful_shutdown_helper_and_signal_handler`, `test_no_project_flag_and_config_defaults`; `test_phase2_concurrency.SignalShutdownTests.test_run_server_clean_shutdown_on_sigint_and_sigterm`, `test_install_signal_handlers_sigint_sigterm_and_non_main_thread`, `WorkerAndShutdownTests.test_shutdown_releases_sse_pollers_workers_and_listening_socket`; `docs/dashboard-api.md` §3.1/§2.1 |
| **NFR-010 AC2** — Logs contain no secret/session values; health endpoint reports service readiness and read-only mode | PASS | `test_phase2_security.CanaryLeakTests.test_canary_session_and_control_sequences_in_path_query_never_logged`; `test_http_server.HttpLimitsAndErrorsTests.test_injected_500_and_dashboard_error_envelopes_and_logs_sanitized`; `test_frontend_harness.HarnessServerTests.test_log_sanitizer_redacts_canaries_controls_and_queries`; `test_phase2_contract` health envelope; `test_http_server.HttpRouteContractTests` health/HEAD; Node `health: renders validation...`, `views-a` health; `phase2-accessibility.md` §5 browser health view |
| **NFR-010 AC3** — Documentation includes recovery steps for port conflicts, corrupt state, missing catalog, permission errors | DEFERRED (T-035) | Final user-facing documentation/troubleshooting (`docs/dashboard.md`, `docs/operations.md`, `docs/troubleshooting.md`) is owned by T-033/T-034 (W8) and verified by T-035; `docs/dashboard-api.md` §5 records structured error/status mapping only |
| **NFR-011 AC1** — Usability review confirms consistent layout/visual language and legible status/limitations across overview, detail, workflow, error states | PARTIAL → T-035 | Phase 2: `phase2-accessibility.md` served-shell checks all Phase 2 views (static/real browser) with zero target-size gaps, shared tokens/status legend, contextual limitations, W3+W4 regression evidence (§8.2/§8.3); Node views-a/b/c/d and shell cases (121/121). W4 gen1 ux-ui findings remediated by T-053/T-055/T-056; W4 gen2 ux-ui review **PASS** with Lows only; fresh independent W4 re-review after T-057/T-058 remains required (not self-certified). Workflow Phase 3 usability review deferred to T-031/T-035. |
| **NFR-011 AC2** — Key pages usable at 1024px width and 200% zoom/320 CSS px reflow without loss of content/controls | PASS | `phase2-accessibility.md` §5/§7: served-shell Chromium at desktop 1280x900, 200%-zoom equivalent 640x450@DPR2 and 320px reflow across all eight Phase 2 screens — 124 assertions/mode pass, 0 fail, no page-level horizontal scroll, no content/control loss, internal scroll bounded; 1024/768/480/320 breakpoints statically verified; T-055 fixed `.views-c .view-link` to >=24px and real-browser target checks now pass (activity 33, documents 53, reader 54 controls per mode); **zero target-size gaps**; fail-closed collector/gate verified |
| **NFR-011 AC3** — No misleading write control; read-only/localhost status and freshness limitations visible in context | PASS | Node `shell: no mutation controls...`; `views-a`/`views-b`/`views-c` no mutation controls/static checks; `phase2-accessibility.md` §4.1/§5.2/§8.1 read-only/localhost badges and contextual limitations (VERIFIED dispatch-level, derived authority, lightweight, protocol parentage, derived documents, active-not-liveness) visible in browser across Phase 2 views; W3 regression evidence §8.2 |
| **NFR-012 AC1** — Plan tasks cover every discovered requirement; each wave has independent code/testing/security reviews + performance/UX where applicable | PASS / PENDING FRESH W4 RE-REVIEW | `PLAN.md` requirement traceability covers FR/NFR/US; wave review gates configured for W1–W8; W4 gen1 review findings (code/testing/performance/ux-ui) were remediated by T-053/T-054/T-055/T-056; W4 gen2 reviews were code/security/performance/ux-ui PASS and testing FAIL with two Mids + Lows whose Mids T-057 remediated and whose evidence Lows T-058 reconciles; fresh independent W4 re-review remains required before Phase 3 (T-058 does not self-certify) |
| **NFR-012 AC2** — All agents inherit model lock; no command/document requests model migration/override or protected-path changes | PASS | Task results (including T-053/T-054/T-055/T-056/T-057/T-058) inherit immutable project model lock; no model override/migration requested; Phase 2/W4-remediation task results list changes limited to dashboard/** test/static/evidence paths, docs/dashboard-api.md and owned evidence/result paths; no protected/control path edits (`orchestration/**`, `.opencode/**`, `.git/**`, `scripts/**`, `opencode.json`, `.autonomous` state). Final model-lock/protected-path check by T-035/W8. |
| **NFR-012 AC3** — Final acceptance review verifies evidence, limitations, read-only boundary and all acceptance criteria before acceptance | PENDING FRESH W4 RE-REVIEW / DEFERRED (T-035) | Final acceptance review is Phase 3/W8 (T-035 + independent final acceptance); fresh W4 re-review gates must pass for Phase 2 before Phase 3 starts. Not executed by T-058. |
| **NFR-013 AC1** — No third-party runtime dependencies/external asset URLs; React/TS/Vite absent unless approved exception | PASS | Repository has no `package.json`/build chain (root inspection/evidence); static native ES modules/SVG/HTML/CSS; Node uses built-in `node:test` only; `test_frontend_harness.FrontendStaticAndNodeTests.test_fixture_loader_and_testkit_are_zero_dependency_and_allowlisted`; Node shell/views static no external URLs; `phase2-accessibility.md` same-origin resources; T-014B/T-015/T-016/T-017/T-018/T-022A/T-022B results state no dependencies added |
| **NFR-013 AC2** — If exception approved: lockfile/build/offline/dependency review evidence; otherwise default zero-dependency verified | PASS | No exception or approval recorded; default zero-dependency implementation verified by AC1 evidence and `phase2-performance.md` stdlib benchmark + Node built-in only; no lockfile/build chain added |
| **NFR-013 AC3** — Backend uses Python stdlib only and adds no pip dependencies | PASS | T-001..T-013/T-022A results: stdlib-only modules (`http.server`, `socketserver`, `unittest`, `json`, `hashlib`, `ssl` none, etc.); full suite runs with system Python 3.13.5 and no installed packages; `docs/dashboard-api.md` runtime scope; preflight `python.stdlib_only_runtime=true` |
| **NFR-014 AC1** — Concurrent requests/SSE clients never mix data/duplicate events/unhandled exceptions; disconnects release subscribers | PASS | `test_phase2_concurrency.AtomicSnapshotConcurrencyTests.test_concurrent_api_and_sse_observe_only_complete_atomic_snapshots`; `test_sse.CapacityAndEvictionTests.*`; `test_sse.SharedPollerTests.test_n_subscribers_cause_at_most_one_shared_read_per_interval`, `test_real_shared_poller_fans_out_and_stops_after_last_unsubscribe`; `test_phase2_sse.RealOrchctlSseTests.test_connection_cap_32_structured_503_and_cleanup`, `test_per_project_isolation_and_independent_sequences`; `test_phase2_concurrency.WorkerAndShutdownTests.test_shutdown_releases_sse_pollers_workers_and_listening_socket` |
| **NFR-014 AC2** — Concurrent temp-root/orchctl state updates do not corrupt reads; reads see old/new complete state; cache keys use revision | PASS | `test_phase2_concurrency.AtomicSnapshotConcurrencyTests.test_concurrent_api_and_sse_observe_only_complete_atomic_snapshots`; `test_health_api.HealthCompositionRaceTests.test_health_mutation_between_engine_calls_retries_one_consistent_revision`, `test_health_reloads_snapshot_when_state_changes_between_load_and_adapter`, `test_health_retries_when_input_fingerprint_changes_between_engine_calls`; `test_health_cache` revision/input fingerprint/debounce tests; `test_phase2_sse.DirectAtomicReplacementTests.test_direct_atomic_replace_emits_one_event_and_suppresses_duplicate`; `phase2-performance.md` health cache/spawn/debounce |
| **NFR-014 AC3** — Connection caps and shutdown behavior tested without leaked threads | PASS | `test_phase2_concurrency.WorkerAndShutdownTests.test_worker_cap_saturation_releases_workers_and_connection_cap`, `test_shutdown_releases_sse_pollers_workers_and_listening_socket`; `test_phase2_readonly.SlowClientAndCapTests.test_connection_worker_cap_returns_structured_503_and_recovers`, `test_slow_header_body_idle_and_nonreading_sse_timeout_evict_threads_return`; `test_http_server.HttpLimitsAndErrorsTests.test_worker_cap_and_slow_client_timeouts`; `test_http_server.CliLifecycleTests.test_graceful_shutdown_helper_and_signal_handler`; `test_phase2_sse` cap 32 cleanup; `test_sse.CapacityAndEvictionTests.*` |
| **NFR-015 AC1** — No service unit, persistent background process startup script, DB schema, or deployment artifact created | PASS | Repository additive dashboard files only; no service/unit/systemd/docker/DB/deployment files in Phase 2 task deliverables/changes; `test_sse` no persistent store; T-022 acceptance inventory; `docs/dashboard-api.md` §1.1 (in-memory observational only); final documentation T-033/T-035 states non-deployment boundary |
| **NFR-015 AC2** — Stopping server leaves canonical state/derived views/project files byte-identical; removing dashboard-only files does not affect orchestration engine behavior | PASS | `test_phase2_concurrency.RealRepositoryIsolationTests.test_temp_state_changes_sse_and_reads_leave_real_repository_write_free`, `test_stable_snapshot_never_reads_secret_or_mutable_roots`; `test_http_server.HttpRouteContractTests.test_real_repository_write_free_and_temp_isolation`, `test_stable_snapshot_never_reads_secret_or_mutable_roots`, `test_phase2_json_endpoints_contract_and_no_writes`; `test_phase2_readonly` hash snapshots; `test_phase2_performance` stable non-secret snapshot/temp-root sentinel/spy tests (§2.4); `test_phase2_concurrency` shutdown tests; no orchestration files edited (additive dashboard tree + contract doc) |
| **NFR-015 AC3** — Operations documentation explains lifecycle, upgrade/view regeneration and non-deployment boundary | DEFERRED (T-035) | `docs/dashboard.md`, `docs/operations.md` etc. are W8 T-033/T-034 deliverables verified by T-035; `docs/dashboard-api.md` currently documents launch/contract boundaries only |

---

### 3.3 User stories (Phase 2 / cross-cutting subset)

| Story / AC | Status | Evidence / deferral |
| --- | --- | --- |
| **US-001 AC1** — Projects overview loads all valid projects and clearly flags degraded/corrupt | PASS | Node `projects: view-model transforms cards, degraded flags, lightweight labels and freshness rows`, `projects: renders cards, lightweight-vs-full-health links, freshness and state panels safely`, `projects: mount loads API, supports empty/error/degraded, retry and focus-preserving refresh`; `phase2-accessibility.md` §5 browser projects overview; backend `test_projects_api.ProjectsListingTests.*` |
| **US-001 AC2** — Each project card exposes stage/plan version/current wave/counts/locked model+version; no sensitive IDs | PASS | Node `projects: view-model transforms cards...`, `projects: renders cards...`; `views-a: malicious titles, ideas and field values stay inert text with no injection`; `phase2-accessibility.md` §5 projects overview; `test_projects_api.ProjectsListingTests.test_healthy_listing_exact_fields_counts_readiness_order_and_envelope`, `test_listing_redacts_and_bounds_title_and_idea_summary`; `docs/dashboard-api.md` §6.2 |
| **US-002 AC1** — Health view shows validation errors/warnings, model consistency, blockers, approvals, blocking findings, next actions | PASS | Node `health: renders validation, dispatch VERIFIED limitation, freshness rows, engine cache and safe refetch`, `health: mount handles loading, degraded error, refresh indicator, refetch update and focus`; `phase2-accessibility.md` §5 browser health view; backend `test_health_api.HealthHealthyTests.*`, `HealthDegradedAndErrorTests.test_blockers_approvals_findings_freshness_next_actions_and_redaction` |
| **US-002 AC2** — Degraded/corrupt projects show actionable error context without crashing dashboard | PASS | Node `health: mount handles loading, degraded error...`; `projects: mount ... degraded`; `project: mount ... degraded errors...`; `app: unknown or missing project shows accessible error...`; backend `test_health_api.HealthDegradedAndErrorTests.*`, `test_projects_api.ProjectDetailTests.test_corrupt_unreadable_and_missing_state_errors_are_structured`; `test_phase2_contract.test_corrupt_state_project_returns_structured_503` |
| **US-003 AC1** — Model-lock view shows locked model/version/source/plugin fingerprint, consistency summary, coverage, violations, migrations | PASS | Node `model-lock: view model maps identity, consistency, coverage, migrations, violations and limitations`, `model-lock: renders identity, consistency, coverage, migrations, violations and redacts token/session values`; `phase2-accessibility.md` §5 browser model-lock view; backend `test_model_lock_agents_delegations.ModelLockApiTests.*` |
| **US-003 AC2** — Dispatch-level VERIFIED limitation stated; session IDs/token hashes/paths absent | PASS | Node `model-lock: renders ... redacts token/session values`; `views-b` limitation assertions; `phase2-accessibility.md` §8.1 VERIFIED limitation static/browser; backend `test_model_lock_agents_delegations.ModelLockApiTests.test_canary_redaction_omits_token_hash_path_and_session_ids`; `test_phase2_security.CanaryLeakTests.*` |
| **US-004 AC1** — Agents view lists catalog agents/assignments; delegations shows parent/child redacted labels, depth, task/review link, result, verification level | PASS | Node `agents: view model maps 29-agent catalog...`, `agents: renders catalog table/details...`; `delegations: view model maps flat list and tree...`, `delegations: renders flat list and nested tree, task/review links, protocol note and redaction`; `phase2-accessibility.md` §5/§6 agents/delegations views; backend `test_model_lock_agents_delegations.AgentsApiTests.*`, `DelegationsApiTests.*` |
| **US-005 AC1** — Activity/workflow update on canonical state change within 2s without losing view state; disconnected visible and recovers on reconnect | PARTIAL → T-035 | Phase 2 activity: backend real-orchctl mutation SSE propagation fresh T-054 p95 836.919 ms / max 836.940 ms (<2s, 4 subscribers x 5 real mutations) in `phase2-performance.md`; `test_phase2_sse.RealOrchctlSseTests.test_real_orchctl_mutation_emits_state_changed_within_budget_no_duplicates`; Node activity SSE merge (`activity: SSE refetch merges newest page without duplicates and announces coalesced updates`) and shell state preservation (`app: preserves project/view/filters/selection/focus across SSE refresh updates`); Node/Chrome connection state + banner transitions (`phase2-accessibility.md` §5.2). Workflow view live update and Phase 3 integrated browser timing deferred to T-027/T-028/T-029/T-030/T-035. |
| **US-009 AC1** — Freshness badges include text and reason/last-evidence time; IN_PROGRESS without fresh evidence never displays ACTIVE | PASS | `test_freshness` all nine states/precedence/boundaries/injected clock (`StateMatrixTests`, `ModelAndViolationTests`, `BoundaryAndClockTests`, `EvidenceSourceTests`); API freshness fields in `test_projects_api`/`test_health_api`/`test_model_lock_agents_delegations`; Node `format: freshness helper renders all nine states with reason, evidence and limitation`, views-a/b freshness surfaces; `phase2-accessibility.md` §8.1 rows in overview/projects/health/agents (9/6/9/11 initial bounded rows, full data on expansion) with state+reason+evidence+icon/ARIA+ACTIVE-not-liveness limitation |
| **US-010 AC1** — Only GET/HEAD accepted; non-loopback binding/Host/Origin rejected; no mutation controls; canary tests prove full session IDs/token/secrets never appear | PASS | `test_phase2_contract.test_methods_405_allow_no_cors_and_no_state_change`; `test_phase2_security.TransportSecurityTests.test_mutating_methods_405..., test_host_and_origin_validation_edge_cases`; `test_http_server.CliLifecycleTests.test_non_loopback_host_and_invalid_port_refused`; Node `shell: no mutation controls...`, `phase2-accessibility.md` §4.1 no forms/inputs/submit; canary `test_phase2_security.CanaryLeakTests.*`, `test_redaction.*`; W4 gen1 read-boundary findings remediated by T-053/T-054 and T-057 guard/snapshot hardening (§2.4); W4 gen2 security review **PASS** with Lows only; fresh independent W4 re-review after T-057/T-058 pending (`PENDING FRESH W4 RE-REVIEW`) |
| **US-012 AC1** — Documented commands run backend unittest + frontend tests without pip/npm installs or network; no database/broker/service required | PARTIAL → T-035 | Phase 2 commands executed in §2.2 (Python unittest **398/398**, Node built-in **121/121**, accessibility 475 checks / 0 gaps; no installs/network per preflight); no `package.json`/npm/DB/broker/service; `test_frontend_harness` zero-dependency/allowlist tests; docs `docs/dashboard-api.md` and final `docs/dashboard.md`/`docs/testing.md` T-033/T-034/T-035. Phase 3 test commands/results deferred to T-029/T-030/T-031/T-035. |
| **US-013 AC1** — `docs/dashboard.md` covers architecture/API/security/freshness/accessibility/tests/performance/limitations/non-goals; derived Markdown renders safely | PARTIAL → T-035 | Derived Markdown safe rendering/allowlist/derived labels/XSS covered (`test_activity_documents`; Node markdown/documents cases; `phase2-accessibility.md` §5 reader headings/derived limitation). `docs/dashboard-api.md` (T-005) is the Phase 2 authoritative contract; `docs/dashboard.md` + README/operations/testing/troubleshooting updates are W8 T-033/T-034 and verified by T-035 — deferred. |
| **US-014 AC1** — All listed failure modes return structured/actionable messages in API and UI with no stack traces/secrets | PARTIAL → T-035 | Phase 2 failure modes: corrupt state/config/catalog/document, unknown/invalid/symlink project, engine timeout/degraded, lock unavailable, port conflict, HTTP limits/methods — covered by `test_health_api`, `test_projects_api`, `test_activity_documents`, `test_phase2_contract`, `test_phase2_security`, `test_http_server`, `test_phase2_readonly`; UI/Node structured error states in views-a/b/c/d and shell; browser health/unknown route recovery static/browser evidence; Phase 3 workflow/drawer/review failure states deferred to T-028/T-029/T-031/T-035. |

---

## 4. Discovery questions Q-001 / Q-002 / Q-004 / Q-005 / Q-006

| Question | Status | Resolution and evidence |
| --- | --- | --- |
| **Q-001** — Node.js availability/version for frontend tests | **ANSWERED** | Node v24.24.0 (`major=24`, built-in `node:test`) available per `collect_preflight()`; aligned with `phase2-performance.md`/`phase2-accessibility.md`; Node wrappers ran **121/121 pass** in T-058 (`duration_ms 1089.288342`, §2.2). Restricted browser harness remains documented fallback (`dashboard/tests/frontend/run_browser_harness.py`, tests in `test_frontend_harness` pass). |
| **Q-002** — Preinstalled headless browser/a11y scanners | **ANSWERED (partial tooling)** | Preinstalled Chromium 156.0.8078.159 and Firefox/Firefox ESR 153.9.0esr detected; axe/pa11y binaries and Playwright/axe_selenium_python modules absent; no installs, network, or writes. T-022B/T-056/T-058 drove Chromium headless via stdlib CDP for served-shell checks (124 pass/0 fail per mode + 33 keyboard checks, 475 checks / 0 gaps); no axe rule scan, Firefox run, or human screen-reader/visual session. Documented limitation, not hidden (`phase2-accessibility.md` §1/§8.4/§9). |
| **Q-004** — Do documented performance budgets hold on target machine with 300-task/20-wave fixture? | **MEASURED — RESOLVED (NO MISS)** | Fresh T-054 default-mode run on the validated 20-project + large fixtures: **27 metrics, 27 pass, 0 miss, 0 unverified** (`phase2-performance.md`, timestamp `2026-12-31T11:57:07+00:00`, runtime 28,026.376 ms; >=20 samples per budget metric; polling interval 2,000 ms). All HTTP/health/cache/ETag/SSE/Markdown/activity/documents/fallback budgets pass; the prior `agents_view_render_300_tasks` miss (p95 237.062 ms, 24,918 DOM nodes) was resolved by T-054 bounded lazy disclosures to p95 **23.115 ms** with max **653 initial DOM nodes** (<3000 cap), no threshold weakened. Fixture sizes/statuses in §1.1; exact benchmark command/path and restricted-shell fallback in `phase2-performance.md`; `test_phase2_performance` 10 tests validated in full suite. |
| **Q-005** — Avoid spawning `orchctl validate` per project while showing useful health | **RESOLVED / VERIFIED** | `/api/projects` uses state.json-only lightweight readiness (`readiness.lightweight=true`, `lightweight_note`), zero orchctl spawn/zero adapter creation (`test_projects_api.ProjectsListingTests.test_listing_never_creates_adapter_or_spawns_orchctl`); fresh T-054 `phase2-performance.md` shows `/api/health` 0 `safe_read_bytes`/`load_snapshot`/`build_index`/`list_projects` calls with p95 **1.968 ms** (20 projects) / **1.596 ms** (large); authoritative validation is `/api/projects/{projectId}/health` cached by revision/fingerprint (`test_health_api`, `test_health_cache`, fresh T-054 health cache/semaphore/debounce evidence: cold 3 spawns, warm 0, debounce 0, semaphore observed max 2 over 6 spawns); UI labels lightweight vs full health and links to health (`views-a` cases, `phase2-accessibility.md` §8). |
| **Q-006** — Project write races during orchctl `save_state` without flicker/misleading validation | **RESOLVED / VERIFIED** | Structured APIs read state.json atomically under pre-existing shared read lock/atomic snapshot; derived documents labeled `derived: true`/not authoritative and fetched independently with their own revision; health cache keyed to revision + lstat/no-follow input fingerprint and refreshes on revision change; transient/degraded/timeout results never cached. Evidence: `test_paths_store.StoreTests.test_read_only_snapshot_*`, `test_phase2_concurrency.AtomicSnapshotConcurrencyTests.test_concurrent_api_and_sse_observe_only_complete_atomic_snapshots`, `test_health_api.HealthCompositionRaceTests.*`, `test_health_cache.*`, `test_phase2_sse.DirectAtomicReplacementTests.test_direct_atomic_replace_emits_one_event_and_suppresses_duplicate`, `docs/dashboard-api.md` §1.1/§6.4/§10, Node health refresh-indicator/previous-model retention cases. Snapshot isolation uses fixed stable non-secret allowlists + temp-root sentinels (§2.4), so concurrent orchestration lifecycle writes do not race tests. |

---

## 5. Remaining limitations, resolved remediation record and honest gaps

1. **Resolved — T-022A performance miss (`agents_view_render_300_tasks`):** the earlier p95 237.062 ms
   (mean 187.485 ms, max 316.266 ms, 24,918 fake-DOM nodes) miss against p95 < 200 ms was remediated by
   T-054's bounded/lazy collapsible agents view (`AGENTS_INITIAL_DOM_NODE_CAP = 3000`, 29 native
   `<details>/<summary>` disclosures, 0 initial usage cards, full 300 profile + 289 assigned task surfaces
   preserved on expansion). Fresh default-mode run: **27/27 pass, 0 miss, 0 unverified**, agents p95
   **23.115 ms** (mean 14.928, max 23.433, n=20), max initial DOM **653 nodes**, payload 284,056 B; no
   threshold weakened. Full details in `phase2-performance.md`; prior miss remains preserved in T-022A
   result history.
2. **Resolved — T-022B target-size gap (`views-c.css` `.view-link`):** T-055 added
   `.views-c .view-link` `display:inline-flex; align-items:center; min-width/min-height:var(--target-min);
   padding; border; hover/aria-current` plus `.vc-links .link-list` spacing/reflow rules; T-053 removed the
   known-gap allowance and made the collector fail-closed. Fresh T-058 run: **475 passed, 0 failed, 0 gaps,
   0 skipped**; real Chromium activity (33), documents (53), reader (54) target-size checks pass in
   desktop1280, zoom200_640 and reflow320; Node 121/121 (`duration_ms 1089.288342`); CSS-parser test
   asserts >=24px and spacing. Prior 2-GAP record is resolved and preserved in T-022B/T-053/T-055 history.
3. **W4 gen1 and gen2 blocking findings remediated:** W4 gen1 code-review High (whole-repo/real-token
   read), testing Mid (whole-real-`.autonomous` snapshot races), performance Mid x2 (agents p95 miss +
   <20 default sample counts; Low polling interval mismatch fixed too), ux-ui Mid (views-c target size),
   and accessibility fail-open/coverage Lows were addressed by T-053/T-054/T-055/T-056. W4 gen2 reviews:
   code/security/performance/ux-ui **PASS** with Lows only; testing **FAIL** with two Mids — snapshot
   write-isolation coverage weakened to a 7-file allowlist, and the intermittent `baseline_workers`
   worker-thread flake — plus Low evidence-traceability/timing findings. T-057 added `RepositoryWriteGuard`
   in concurrency/http/readonly modules with lexical `.autonomous`/`.opencode` checks and guard self-tests,
   made `fingerprint_tree()` refuse `REPO_ROOT`, broadened spies, fixed the baseline with bounded
   `wait_until(3.0)`, hardened bytecode cleanup/child env; T-058 reran verification (398 Python/121 Node,
   475/0/0 accessibility, 3 stress runs + slow-client ×20, full verbatim Appendix A) and reconciled
   timing/read-boundary wording. Fresh independent W4 re-review remains required before Phase 3.
4. **Tooling limitations (Q-002):** no axe-core/pa11y/Playwright installed (none installed; no network);
   browser checks use custom stdlib CDP/DOM/computed-style assertions and standards-based contrast math, not
   a third-party WCAG rule engine; **Chromium only** (Firefox preinstalled but not driven); no human
   screen-reader/visual/screenshot/manual physical-keyboard session (keyboard walkthrough is automated
   CDP real key events); real-browser harness exercises agents only collapsed (expansion is Node fake-DOM
   only); frontend performance timings use deterministic **Node fake DOM**, not real browser layout/paint,
   so no browser-layout timing is claimed; Chromium keeps `--no-sandbox`/local ephemeral CDP residual with
   T-057 minimized child environment.
5. **No real-browser end-to-end SSE mutation → DOM update timing:** Phase 2 live-update evidence is backend
   SSE propagation with real copied-orchctl mutations (fresh T-054 p95 836.919 ms / max 836.940 ms < 2 s
   across 4 subscribers x 5 mutations) plus Node fake-DOM SSE refetch/merge and shell state-preservation
   cases; served-shell checks cover connection banner/aria-live transitions but not a real browser state
   mutation and DOM timestamp. Integrated browser timing remains for W7/T-030/T-031 and Phase 3 T-035.
6. **Restricted-shell no-bytecode fallback (current session):** T-058's shell rejected
   `PYTHONDONTWRITEBYTECODE=1 python3 -B ...`, `PYTHONDONTWRITEBYTECODE=1 python3 ...` and
   `python3 -B ...` with `permission.rejected` before execution; none are claimed as run. Plain allowed
   `python3 -m unittest ...` and `node --test ...` commands were run; T-057 process-scoped cleanup plus
   full-suite cleanup and directory inspection confirmed no `__pycache__`/`.pyc`/`.pyo` under `dashboard/`.
   A reviewer with broader shell permissions should rerun the prefixed canonical commands for independent
   confirmation.
7. **Remaining Low advisories (advisory, non-blocking, unowned by T-058):**
   - `#connection-status` and `#connection-banner` still carry redundant `role=status`/`aria-live=polite`
     alongside the single verified `#shell-live-region` (potential duplicate AT announcement; W3 gen2/W4
     gen1+gen2 Low; unowned in T-058; carry to W7/final).
   - Older unmodified W1–W3 test modules still duplicate per-module bytecode cleanup helpers, including a
     broad `rglob("__pycache__")` atexit helper in `test_activity_documents.py`; T-057 hardened its owned
     modules to process-scoped cleanup; code-review W4-gen1/W4-gen2 Low maintainability advisory remains.
   - Agents lazy disclosure refresh resets expanded/focused state (ux-ui W4-gen2 Low) and per-agent
     expansion DOM is unbounded for a single agent with many tasks (performance W4-gen2 Low); unowned
     `agents.mjs`.
   - `test_phase2_performance.py` snapshot spy covers only `Path.read_bytes`/`os.lstat` (T-054 unowned),
     `phase2_perf_bench.py` Node harness lacks explicit sanitized env and its limitations string
     understates detected browser availability (T-054 unowned), contract parameter-cell parser free-text
     handling remains a Low (T-053 unowned), and performance test-gate miss leniency remains a Low (T-054
     unowned).
   - Accepted local-scale performance costs recorded in `phase2-performance.md`: JSON ETag 304 path
     rebuilds/hashes canonical `/api/projects` body (p95 150.355 ms, within 250 ms); SSE shared poller
     metadata read on 300-task fixture mean 49.671 ms / p95 55.405 ms per 1 s poll (informational, shared
     across subscribers).
   - The former unowned `test_phase2_readonly.SlowClientAndCapTests` baseline worker-thread timing flake
     is **resolved by T-057** via bounded `wait_until`; fresh T-058 stress evidence: 3 combined runs
     `Ran 45 tests` each `OK` (14.207s/14.162s/13.981s), slow-client ×20 `Ran 20 tests in 21.329s`, full
     suite `Ran 398 tests in 166.816s` with no baseline failure.
   - `project.mjs` freshness-note wording Low is **resolved** by T-055 (views-a Node test passes).
8. **Accepted redaction residual (documented, not a new gap):** unlabeled non-`ses_` free-text session ids
   outside keyed context and unlabeled 64-hex values outside token context remain outside keyed/prefix
   redaction as documented in `docs/dashboard-api.md` §9.1.1 and `test_redaction.RedactionTextTests.test_accepted_residual_unlabeled_hex_only_in_token_context`; no general secret-detection overclaim is made.
9. **Regression commands not re-run by T-056/T-058:** existing orchestration 97-test suite, smoke lifecycle,
   OpenCode agent/config checks, and strict governance/consistency verifiers were not executed by the
   restricted-shell T-056/T-058 evidence-refresh attempts (no-bytecode/shell constraints); no
   protected/orchestration/config/plugin/`.opencode` files were modified by Phase 2/W4-remediation task
   results. Final W8 T-035/T-033 regression owns their executed evidence.
10. **Phase 3-only items explicitly deferred to T-035:** workflow/task/review APIs and DAG/filter/zoom/drawer
    UI, Phase 3 performance/layout/render budgets and integrated browser timing, full accessibility Phase 3
    evidence, final documentation (`docs/dashboard.md`, README/operations/testing/troubleshooting), final
    full FR/NFR/US traceability matrix and final independent acceptance review.

---

## 6. Protected paths, read-only boundary and Phase 2 acceptance readiness

- **T-058 writes:** only the three owned evidence files `dashboard/evidence/phase2-acceptance.md`,
  `dashboard/evidence/phase2-accessibility.md` and `dashboard/evidence/w4-remediation-verification.md`
  (plus the required result JSON under
  `.autonomous/projects/20261230-phase-2-phase-3-autonomous-orche/RESULTS/`). No source, test, CSS,
  orchestration, `.opencode`, `scripts`, `opencode.json`, `.git`, or `.autonomous` state file was edited.
  `dashboard/evidence/phase2-performance.md` was written by T-054 only and only referenced here.
- **Corrected read-boundary and isolation confirmation (supersedes prior false/overbroad claims):** all
  executed tests use temp roots/loopback servers with injected `data_root`/`static_root`; fixtures use
  copied real `orchctl` and synthetic canary tokens in temp roots only. T-053/T-054 replaced
  whole-repository and whole-real-`.autonomous` content snapshots with fixed stable non-secret dashboard
  allowlists plus temp-root sentinels; T-057 added `RepositoryWriteGuard` (process-wide audit hook that
  blocks/records write-capable operations targeting the real repository outside allowed temp roots, with
  lexical `.autonomous`/`.opencode` checks and self-tests) and made `fingerprint_tree()` refuse `REPO_ROOT`
  and any root under/containing it, with broadened read/stat spies and allowlist negative self-tests.
  `test_phase2_concurrency.RealRepositoryIsolationTests.test_stable_snapshot_never_reads_secret_or_mutable_roots`,
  `test_http_server.HttpRouteContractTests.test_stable_snapshot_never_reads_secret_or_mutable_roots`,
  `test_phase2_performance.Phase2PerformanceBenchmarkTests.test_snapshot_never_reads_secret_or_mutable_roots`
  and `DefaultModeBenchmarkTests.test_default_report_leaves_repository_and_temp_root_unchanged` pass and
  prove via read/stat spies that **no real `.runtime-token`, secret/`.env`/key file, or real `.autonomous`
  project state content is read/stat'ed/modified** by those snapshot/guard helpers. The shared T-006
  fixture builder copies only sanctioned non-secret source (`orchestration/*`, `.opencode/agents/*.md`,
  `.opencode/plugins/model-lock.ts`, `opencode.json`) read-only into temporary roots and writes synthetic
  tokens there. `test_phase2_readonly` hash snapshots and temp-root snapshot tests pass; no bytecode
  remains under `dashboard/` (verified by directory listing §2.2). Fresh T-058 stress runs (3×45 tests OK;
  slow-client ×20 OK; full 398-test suite OK) pass with zero guard violations.
- **Phase 2 acceptance readiness:** all Phase 2 backend tests (**398/398**, `Ran 398 tests in 166.816s`),
  frontend Node cases (**121/121**, `duration_ms 1089.288342`), accessibility checks (**475 passed / 0
  failed / 0 gaps / 0 skipped** via `test_phase2_accessibility` **11 tests** and
  `phase2_accessibility_checks` **8 tests**), repeated stress runs (3×45 tests OK; slow-client ×20 OK) and
  preflight tests (**3/3**) pass; fresh T-054 performance evidence (**27/27 pass, 0 miss**, agents p95
  23.115 ms, 653 initial DOM nodes, >=20 samples, 2000 ms polling interval) and refreshed T-058
  accessibility evidence (zero target-size gaps) exist and are referenced. Phase 2 is **ready for fresh
  independent W4 re-review gates (code, testing, security, performance, ux-ui)**; this artifact does not
  self-certify acceptance. W4 gen1 blocking findings were remediated by T-053/T-054/T-055/T-056; W4 gen2
  reviews were code/security/performance/ux-ui PASS (Lows only) and testing FAIL (two Mids + Lows) whose
  Mids were remediated by T-057 and whose evidence Lows are reconciled by T-058; the orchestrator/W4
  reviewers must confirm no Blocker/High/Mid findings and confirm the fresh evidence before any Phase 3
  task starts. Remaining tooling limitations and Low advisories are disclosed in §5 and
  `phase2-accessibility.md` §8.4. No Phase 3 task was started or modified by T-058.
