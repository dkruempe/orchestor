# W4 Remediation Verification Evidence (T-058)

- **Task:** T-058 — record stable W4 remediation verification evidence and reconcile Phase 2
  accessibility/acceptance evidence.
- **Project:** `20261230-phase-2-phase-3-autonomous-orche`
- **Date:** 2026-12-31
- **Owner:** `integration-engineer`
- **Owned artifacts:** `dashboard/evidence/w4-remediation-verification.md` (new; this file),
  `dashboard/evidence/phase2-accessibility.md`, `dashboard/evidence/phase2-acceptance.md`.
- **Overall classification:** **VERIFIED — FRESH W4 REMEDIATION VERIFICATION GREEN.** Every required
  verification command recorded below exited 0: full Python suite **398 tests in 166.816s / OK**, Node
  wrappers **121 pass / 0 fail** (`duration_ms 1089.288342`), `test_phase2_accessibility` **11 tests
  in 20.175s / OK** with **475 passed / 0 failed / 0 gaps / 0 skipped**, `phase2_accessibility_checks`
  **8 tests in 20.219s / OK** with the same 475/0/0, `PreflightTests` **3 tests in 0.254s / OK**, and
  repeated targeted concurrency/readonly/http_server stress runs plus repeated slow-client checks all
  passed. No `__pycache__`/`.pyc`/`.pyo` bytecode remains under `dashboard/`. Only the three owned
  evidence files (plus the required result JSON under `.autonomous/.../RESULTS/`) were written.

This artifact is the stable T-058 verification record after W4 gen2 remediation (T-057 write-isolation
guard / worker-flake / cleanup / child-env fixes and T-058 evidence reconciliation). It **supersedes
the T-056 timing figures** previously recorded in `phase2-accessibility.md` and `phase2-acceptance.md`
(389 tests / 165.943s and 165.977s): all Phase 2 evidence files now consistently cite the fresh
**398 tests in 166.816s** run and the fresh accessibility/Node/Preflight timings recorded below. The
T-054 performance evidence (`dashboard/evidence/phase2-performance.md`, unchanged by T-058) remains the
referenced performance source: report timestamp `2026-12-31T11:57:07+00:00`, runtime **28,026.376 ms**,
**27 metrics / 27 pass / 0 miss / 0 unverified**, >=20 samples per budget metric, agents p95
**23.115 ms** (n=20, mean 14.928, max 23.433), max initial DOM **653 nodes** (cap 3,000), 29 collapsed
disclosures, 0 initial usage cards, configured/harness/default SSE poll interval **2,000 ms**.

---

## 1. Environment and restricted-shell command policy

| Item | Value |
| --- | --- |
| Repository / CWD | `/home/dominik/orchestor` |
| Platform / system | Linux 6.12.116+deb13-amd64, x86_64 |
| Python | CPython 3.13.5 (stdlib only) |
| Node.js | v24.24.0 (built-in `node:test`) |
| Browser / a11y probe | Chromium 156.0.8078.159 and Firefox/Firefox ESR 153.9.0esr preinstalled; axe/pa11y/Playwright/axe_selenium_python absent (no installs, no network) |

**Canonical prefixed commands were rejected by the restricted shell before execution** and are not
claimed as run. Actual attempted commands and exact rejection:

| Attempted command | Result |
| --- | --- |
| `PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest dashboard.tests.test_fixtures.PreflightTests -v` | `{"error":{"type":"permission.rejected","message":"Permission denied: shell"}}` (not executed) |
| `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest dashboard.tests.test_fixtures.PreflightTests -v` | `{"error":{"type":"permission.rejected","message":"Permission denied: shell"}}` (not executed) |
| `python3 -B -m unittest dashboard.tests.test_fixtures.PreflightTests -v` | `{"error":{"type":"permission.rejected","message":"Permission denied: shell"}}` (not executed) |

Allowed restricted-shell fallback commands actually executed were plain `python3 -m unittest ...`,
`node --test ...` and `ls -la ...`. Dashboard test modules set `sys.dont_write_bytecode = True` and
remove process-created bytecode; the final full-suite run ended with no `__pycache__`, `.pyc` or
`.pyo` in the inspected `dashboard/` directories (see §2 command #10 and §3.8). T-057 hardened its four
owned modules to process-scoped loaded-module mtime-gated cleanup and a minimal child environment for
the accessibility Node/Chromium subprocesses. Older unmodified W1–W3 test modules still carry
per-module cleanup helpers (including a broad `rglob("__pycache__")` helper in
`dashboard/tests/test_activity_documents.py`), which is recorded as a remaining non-blocking Low
advisory in §5; it is outside T-058 owned paths and not modified here.

---

## 2. Executed commands, exit codes and timing summary

All commands ran from `/home/dominik/orchestor`.

| # | Command | Exit | Captured result / timing |
| --- | --- | ---: | --- |
| 1 | `python3 -m unittest dashboard.tests.test_fixtures.PreflightTests -v` | **0** | `Ran 3 tests in 0.254s` / `OK` (prior identical invocation in this session: `Ran 3 tests in 0.249s` / `OK`) |
| 2 | `node --test dashboard/tests/frontend/node/*.test.mjs` | **0** | `tests 121`, `pass 121`, `fail 0`, `cancelled 0`, `skipped 0`, `todo 0`, `duration_ms 1089.288342` |
| 3 | `python3 -m unittest dashboard.tests.test_phase2_accessibility -v` | **0** | `Ran 11 tests in 20.175s` / `OK`; `Phase 2 accessibility checks: PASS (475 passed, 0 failed, 0 gaps, 0 skipped, 475 total)`; `browser.served_shell_summary` 124 pass / 0 fail in desktop1280, zoom200_640, reflow320 |
| 4 | `python3 -m unittest dashboard.tests.phase2_accessibility_checks -v` | **0** | `Ran 8 tests in 20.219s` / `OK`; `Phase 2 accessibility checks: PASS (475 passed, 0 failed, 0 gaps, 0 skipped, 475 total)`; zero gaps |
| 5 | `python3 -m unittest dashboard.tests.test_phase2_concurrency dashboard.tests.test_phase2_readonly dashboard.tests.test_http_server -v` | **0** | Stress run 1/3: `Ran 45 tests in 14.207s` / `OK` |
| 6 | `python3 -m unittest dashboard.tests.test_phase2_concurrency dashboard.tests.test_phase2_readonly dashboard.tests.test_http_server` | **0** | Stress run 2/3: `Ran 45 tests in 14.162s` / `OK` |
| 7 | `python3 -m unittest dashboard.tests.test_phase2_concurrency dashboard.tests.test_phase2_readonly dashboard.tests.test_http_server` | **0** | Stress run 3/3: `Ran 45 tests in 13.981s` / `OK` |
| 8 | `python3 -m unittest` with `dashboard.tests.test_phase2_readonly.SlowClientAndCapTests.test_slow_header_body_idle_and_nonreading_sse_timeout_evict_threads_return` passed 20 times as positional test names | **0** | `Ran 20 tests in 21.329s` / `OK` (repeated slow-client baseline/eviction stress, no intermittent baseline_workers failure) |
| 9 | `python3 -m unittest discover -s dashboard/tests -t . -v > dashboard/evidence/w4-remediation-verification.md 2>&1` | **0** | Full suite: `Ran 398 tests in 166.816s` / `OK`; complete verbatim captured stdout/stderr is preserved in **Appendix A** of this file |
| 10 | `ls -la dashboard dashboard/tests dashboard/tests/frontend dashboard/tests/frontend/cases dashboard/tests/frontend/node dashboard/tests/fixtures dashboard/static dashboard/static/css dashboard/static/js dashboard/static/js/views dashboard/evidence` | **0** | Only expected source/test/evidence files listed; **no `__pycache__`, `.pyc` or `.pyo`** under any inspected `dashboard/` directory; the three owned evidence files are present |

**Referenced performance evidence (not rerun by T-058):**
`dashboard/evidence/phase2-performance.md` (T-054) — fresh default-mode report
`2026-12-31T11:57:07+00:00`, runtime `28,026.376 ms`, **27 metrics: 27 pass, 0 miss, 0 unverified**;
default sample plan 20 measured HTTP samples + 3 warmup, Markdown 20 samples per pattern (aggregate
n=60 each), activity 20 iterations, view render 20 + 2 warmup, SSE polling fallback n=20, SSE
propagation 5 real mutations x 4 subscribers = n=20; polling interval configured/harness/default
**2,000 ms**; `agents_view_render_300_tasks` p95 **23.115 ms** (mean 14.928, max 23.433, n=20),
max initial DOM **653 nodes** (`AGENTS_INITIAL_DOM_NODE_CAP = 3000`), 29 collapsed disclosures,
0 initial usage cards, 300 profile + 289 assigned task surfaces preserved; `/api/health` p95
1.968 ms / 1.596 ms with zero eager state reads; `documents_view_render_300_tasks` p95 21.352 ms;
activity limit=100 p95 60.922 ms / 19,479 B and limit=500 p95 125.706 ms / 107,040 B; SSE
propagation p95 836.919 ms / max 836.940 ms (<2000 ms); SSE polling fallback p95 70.663 ms. The
prior T-022A agents miss is resolved without weakening thresholds. `test_phase2_performance` (10
tests) ran and passed inside the 398-test full suite.

---

## 3. Verbatim command outputs (captured in this session)

### 3.1 PreflightTests (command #1)

```text
test_collect_preflight_structure_and_q_evidence (dashboard.tests.test_fixtures.PreflightTests.test_collect_preflight_structure_and_q_evidence) ... ok
test_preflight_cli_exits_zero_and_writes_nothing (dashboard.tests.test_fixtures.PreflightTests.test_preflight_cli_exits_zero_and_writes_nothing) ... ok
test_preflight_source_has_no_write_or_network_operations (dashboard.tests.test_fixtures.PreflightTests.test_preflight_source_has_no_write_or_network_operations) ... ok

----------------------------------------------------------------------
Ran 3 tests in 0.254s

OK
```

### 3.2 Node wrappers (command #2) — verbatim selected lines and summary

All 121 individual checks reported `✔`; verbatim summary and representative lines:

```text
✔ views-a: project freshness note uses shared Summary evaluated at wording and limitation (3.341322ms)
✔ views-b: agents: renders bounded lazy disclosures, catalog table/details, usage freshness per surface, verification qualification and redaction (35.917731ms)
✔ views-b: bounded initial DOM and lazy disclosure keep a large task payload capped per expansion (51.603427ms)
✔ views-c: views-c.css keeps >=24px related-view link targets with spacing (6.207127ms)
✔ views-c: related-view links enforce >=24px targets, spacing, focus and reflow contract (21.425391ms)
ℹ tests 121
ℹ suites 0
ℹ pass 121
ℹ fail 0
ℹ cancelled 0
ℹ skipped 0
ℹ todo 0
ℹ duration_ms 1089.288342
```

### 3.3 Repeated targeted concurrency/readonly/http_server stress runs (commands #5–#7)

Stress run 1/3 (`-v`, 45 tests) verbatim output:

```text
test_concurrent_api_and_sse_observe_only_complete_atomic_snapshots (dashboard.tests.test_phase2_concurrency.AtomicSnapshotConcurrencyTests.test_concurrent_api_and_sse_observe_only_complete_atomic_snapshots) ... ok
test_fingerprint_tree_refuses_repository_root_and_allows_temp_root (dashboard.tests.test_phase2_concurrency.RealRepositoryIsolationTests.test_fingerprint_tree_refuses_repository_root_and_allows_temp_root) ... ok
test_stable_snapshot_allowlist_rejects_forbidden_paths_before_reads (dashboard.tests.test_phase2_concurrency.RealRepositoryIsolationTests.test_stable_snapshot_allowlist_rejects_forbidden_paths_before_reads) ... ok
test_stable_snapshot_never_reads_secret_or_mutable_roots (dashboard.tests.test_phase2_concurrency.RealRepositoryIsolationTests.test_stable_snapshot_never_reads_secret_or_mutable_roots) ... ok
test_temp_state_changes_sse_and_reads_leave_real_repository_write_free (dashboard.tests.test_phase2_concurrency.RealRepositoryIsolationTests.test_temp_state_changes_sse_and_reads_leave_real_repository_write_free)
Temp mutations/reads/SSE trigger zero in-process repository writes. ... ok
test_write_guard_blocks_repository_writes_before_creating_or_modifying_files (dashboard.tests.test_phase2_concurrency.RealRepositoryIsolationTests.test_write_guard_blocks_repository_writes_before_creating_or_modifying_files) ... ok
test_install_signal_handlers_sigint_sigterm_and_non_main_thread (dashboard.tests.test_phase2_concurrency.SignalShutdownTests.test_install_signal_handlers_sigint_sigterm_and_non_main_thread) ... ok
test_run_server_clean_shutdown_on_sigint_and_sigterm (dashboard.tests.test_phase2_concurrency.SignalShutdownTests.test_run_server_clean_shutdown_on_sigint_and_sigterm) ... ok
test_shutdown_releases_sse_pollers_workers_and_listening_socket (dashboard.tests.test_phase2_concurrency.WorkerAndShutdownTests.test_shutdown_releases_sse_pollers_workers_and_listening_socket) ... ok
test_worker_cap_saturation_releases_workers_and_connection_cap (dashboard.tests.test_phase2_concurrency.WorkerAndShutdownTests.test_worker_cap_saturation_releases_workers_and_connection_cap) ... ok
test_absent_and_0444_lock_health_degraded_zero_spawn_no_writes (dashboard.tests.test_phase2_readonly.LockReadOnlyTests.test_absent_and_0444_lock_health_degraded_zero_spawn_no_writes) ... ok
test_preexisting_lock_readonly_snapshot_all_routes_and_health_ok (dashboard.tests.test_phase2_readonly.LockReadOnlyTests.test_preexisting_lock_readonly_snapshot_all_routes_and_health_ok) ... ok
test_readonly_snapshot_all_read_routes_with_absent_and_0444_lock (dashboard.tests.test_phase2_readonly.LockReadOnlyTests.test_readonly_snapshot_all_read_routes_with_absent_and_0444_lock) ... ok
test_cross_project_symlink_and_traversal_rejection (dashboard.tests.test_phase2_readonly.ReadOnlyBoundaryTests.test_cross_project_symlink_and_traversal_rejection) ... ok
test_fingerprint_tree_refuses_repository_root_and_allows_temp_root (dashboard.tests.test_phase2_readonly.ReadOnlyBoundaryTests.test_fingerprint_tree_refuses_repository_root_and_allows_temp_root) ... ok
test_repository_write_guard_blocks_before_creating_or_modifying_files (dashboard.tests.test_phase2_readonly.ReadOnlyBoundaryTests.test_repository_write_guard_blocks_before_creating_or_modifying_files) ... ok
test_route_allowlist_mutating_methods_404_controls_and_no_writes (dashboard.tests.test_phase2_readonly.ReadOnlyBoundaryTests.test_route_allowlist_mutating_methods_404_controls_and_no_writes) ... ok
test_connection_worker_cap_returns_structured_503_and_recovers (dashboard.tests.test_phase2_readonly.SlowClientAndCapTests.test_connection_worker_cap_returns_structured_503_and_recovers) ... ok
test_host_origin_csp_and_security_headers_on_read_routes (dashboard.tests.test_phase2_readonly.SlowClientAndCapTests.test_host_origin_csp_and_security_headers_on_read_routes) ... ok
test_slow_header_body_idle_and_nonreading_sse_timeout_evict_threads_return (dashboard.tests.test_phase2_readonly.SlowClientAndCapTests.test_slow_header_body_idle_and_nonreading_sse_timeout_evict_threads_return) ... ok
test_busy_port_reports_sanitized_error (dashboard.tests.test_http_server.CliLifecycleTests.test_busy_port_reports_sanitized_error) ... ok
test_graceful_shutdown_helper_and_signal_handler (dashboard.tests.test_http_server.CliLifecycleTests.test_graceful_shutdown_helper_and_signal_handler) ... dashboard: GET /api/health 200
ok
test_no_project_flag_and_config_defaults (dashboard.tests.test_http_server.CliLifecycleTests.test_no_project_flag_and_config_defaults) ... usage: python3 -B -m dashboard.server [-h] [--port PORT] [--host HOST]
python3 -B -m dashboard.server: error: unrecognized arguments: --project demo
ok
test_non_loopback_host_and_invalid_port_refused (dashboard.tests.test_http_server.CliLifecycleTests.test_non_loopback_host_and_invalid_port_refused) ... ok
test_health_project_count_guard_isolated (dashboard.tests.test_http_server.HealthProjectCountHttpTests.test_health_project_count_guard_isolated) ... ok
test_health_project_count_lightweight_matches_list_projects (dashboard.tests.test_http_server.HealthProjectCountHttpTests.test_health_project_count_lightweight_matches_list_projects) ... ok
test_injected_500_and_dashboard_error_envelopes_and_logs_sanitized (dashboard.tests.test_http_server.HttpLimitsAndErrorsTests.test_injected_500_and_dashboard_error_envelopes_and_logs_sanitized) ... ok
test_worker_cap_and_slow_client_timeouts (dashboard.tests.test_http_server.HttpLimitsAndErrorsTests.test_worker_cap_and_slow_client_timeouts) ... ok
test_api_etag_changes_after_state_change_never_stale (dashboard.tests.test_http_server.HttpRouteContractTests.test_api_etag_changes_after_state_change_never_stale) ... ok
test_fingerprint_tree_refuses_repository_root_and_allows_temp_root (dashboard.tests.test_http_server.HttpRouteContractTests.test_fingerprint_tree_refuses_repository_root_and_allows_temp_root) ... ok
test_health_and_head_etag_behavior (dashboard.tests.test_http_server.HttpRouteContractTests.test_health_and_head_etag_behavior) ... ok
test_phase2_json_endpoints_contract_and_no_writes (dashboard.tests.test_http_server.HttpRouteContractTests.test_phase2_json_endpoints_contract_and_no_writes) ... ok
test_real_repository_write_free_and_temp_isolation (dashboard.tests.test_http_server.HttpRouteContractTests.test_real_repository_write_free_and_temp_isolation)
Read routes produce zero in-process repo writes; temp root is stable. ... ok
test_stable_snapshot_allowlist_rejects_forbidden_paths_before_reads (dashboard.tests.test_http_server.HttpRouteContractTests.test_stable_snapshot_allowlist_rejects_forbidden_paths_before_reads) ... ok
test_stable_snapshot_never_reads_secret_or_mutable_roots (dashboard.tests.test_http_server.HttpRouteContractTests.test_stable_snapshot_never_reads_secret_or_mutable_roots) ... ok
test_host_and_origin_validation (dashboard.tests.test_http_server.HttpTransportSecurityTests.test_host_and_origin_validation) ... ok
test_request_limits_malformed_targets_and_content_type (dashboard.tests.test_http_server.HttpTransportSecurityTests.test_request_limits_malformed_targets_and_content_type) ... ok
test_static_serving_mime_symlink_traversal_and_cache (dashboard.tests.test_http_server.HttpTransportSecurityTests.test_static_serving_mime_symlink_traversal_and_cache) ... ok
test_canonical_json_and_error_envelope_scrubbing (dashboard.tests.test_http_server.RouteRegistryTests.test_canonical_json_and_error_envelope_scrubbing) ... ok
test_phase3_good_registration_and_fail_visible_broken_modules (dashboard.tests.test_http_server.RouteRegistryTests.test_phase3_good_registration_and_fail_visible_broken_modules) ... ok
test_route_specs_phase2_allowlist_and_phase_filtered_views (dashboard.tests.test_http_server.RouteRegistryTests.test_route_specs_phase2_allowlist_and_phase_filtered_views) ... ok
test_sse_headers_head_no_subscription_cap_and_cleanup (dashboard.tests.test_http_server.SseHttpIntegrationTests.test_sse_headers_head_no_subscription_cap_and_cleanup) ... ok
test_sse_write_timeout_marks_and_unsubscribes_and_head_no_subscribe (dashboard.tests.test_http_server.SseHttpIntegrationTests.test_sse_write_timeout_marks_and_unsubscribes_and_head_no_subscribe) ... ok
test_project_count_missing_and_unsafe_projects_root (dashboard.tests.test_http_server.StoreProjectCountTests.test_project_count_missing_and_unsafe_projects_root) ... ok
test_project_ids_and_count_match_list_projects_without_reads (dashboard.tests.test_http_server.StoreProjectCountTests.test_project_ids_and_count_match_list_projects_without_reads) ... ok

----------------------------------------------------------------------
Ran 45 tests in 14.207s

OK
```

Stress run 2/3 verbatim output:

```text
.....................dashboard: GET /api/health 200
.usage: python3 -B -m dashboard.server [-h] [--port PORT] [--host HOST]
python3 -B -m dashboard.server: error: unrecognized arguments: --project demo
.......................
----------------------------------------------------------------------
Ran 45 tests in 14.162s

OK
```

Stress run 3/3 verbatim output:

```text
.....................dashboard: GET /api/health 200
.usage: python3 -B -m dashboard.server [-h] [--port PORT] [--host HOST]
python3 -B -m dashboard.server: error: unrecognized arguments: --project demo
.......................
----------------------------------------------------------------------
Ran 45 tests in 13.981s

OK
```

### 3.4 Repeated slow-client stress (command #8)

Command (test id repeated 20 times as positional unittest names):
`python3 -m unittest` `dashboard.tests.test_phase2_readonly.SlowClientAndCapTests.test_slow_header_body_idle_and_nonreading_sse_timeout_evict_threads_return` ×20.

Verbatim output:

```text
....................
----------------------------------------------------------------------
Ran 20 tests in 21.329s

OK
```

### 3.5 Accessibility wrapper (command #3)

`python3 -m unittest dashboard.tests.test_phase2_accessibility -v` — exit 0. Verbatim test lines, summary/evidence lines and browser summary:

```text
test_gap_makes_collector_not_ok_and_summary_fail (dashboard.tests.test_phase2_accessibility.TestCheckCollectorFailClosed.test_gap_makes_collector_not_ok_and_summary_fail) ... ok
test_main_exits_nonzero_when_only_gap_present (dashboard.tests.test_phase2_accessibility.TestCheckCollectorFailClosed.test_main_exits_nonzero_when_only_gap_present) ... ok
test_main_exits_zero_only_when_no_fail_or_gap (dashboard.tests.test_phase2_accessibility.TestCheckCollectorFailClosed.test_main_exits_zero_only_when_no_fail_or_gap) ... ok
test_00_no_failures_or_gaps (dashboard.tests.test_phase2_accessibility.TestPhase2Accessibility.test_00_no_failures_or_gaps) ... ok
test_01_static_shell_and_assets (dashboard.tests.test_phase2_accessibility.TestPhase2Accessibility.test_01_static_shell_and_assets) ... ok
test_02_css_and_contrast (dashboard.tests.test_phase2_accessibility.TestPhase2Accessibility.test_02_css_and_contrast) ... ok
test_03_freshness_limitations_and_documents (dashboard.tests.test_phase2_accessibility.TestPhase2Accessibility.test_03_freshness_limitations_and_documents) ... ok
test_04_preflight_q001_q002 (dashboard.tests.test_phase2_accessibility.TestPhase2Accessibility.test_04_preflight_q001_q002) ... ok
test_05_node_wrappers_executed (dashboard.tests.test_phase2_accessibility.TestPhase2Accessibility.test_05_node_wrappers_executed) ... ok
test_06_served_shell_browser_checks (dashboard.tests.test_phase2_accessibility.TestPhase2Accessibility.test_06_served_shell_browser_checks) ... ok
test_07_bytecode_cleanup_is_process_scoped_and_mtime_gated (dashboard.tests.test_phase2_accessibility.TestPhase2Accessibility.test_07_bytecode_cleanup_is_process_scoped_and_mtime_gated) ... ok
Phase 2 accessibility checks: PASS (475 passed, 0 failed, 0 gaps, 0 skipped, 475 total)
Selected evidence details:
  [PASS] css.target_min_token: --target-min: 24px
  [PASS] css.reduced_motion: base + views-a/b/c reduced-motion rules
  [PASS] css.target_size_24px: 
  [PASS] contrast.text_tokens_aa: min_ratio=5.23; 
  [PASS] contrast.focus_non_text_3to1: color-bg=6.41, color-surface=6.70, color-surface-alt=6.12
  [PASS] preflight.q001_node: node=v24.24.0 major=24
  [PASS] preflight.q002_answered_honestly: browsers=['chromium', 'firefox', 'firefox-esr'] a11y=[] playwright=False
  [PASS] node.wrappers_executed: exit=0 {'tests': 121, 'pass': 121, 'fail': 0, 'cancelled': 0, 'skipped': 0, 'todo': 0} node=v24.24.0
  [PASS] browser.desktop1280.view.activity.target_sizes_24px: checked=33; 
  [PASS] browser.desktop1280.view.documents.target_sizes_24px: checked=53; 
  [PASS] browser.desktop1280.documents.reader.target_sizes_24px: checked=54; 
  [PASS] browser.zoom200_640.view.activity.target_sizes_24px: checked=33; 
  [PASS] browser.zoom200_640.view.documents.target_sizes_24px: checked=53; 
  [PASS] browser.zoom200_640.documents.reader.target_sizes_24px: checked=54; 
  [PASS] browser.reflow320.view.activity.target_sizes_24px: checked=33; 
  [PASS] browser.reflow320.view.documents.target_sizes_24px: checked=53; 
  [PASS] browser.reflow320.documents.reader.target_sizes_24px: checked=54; 
  [PASS] browser.served_shell_summary: [{"fail": 0, "name": "desktop1280", "pass": 124, "viewport": "1280x900@1.0"}, {"fail": 0, "name": "zoom200_640", "pass": 124, "viewport": "640x450@2.0"}, {"fail": 0, "name": "reflow320", "pass": 124, "viewport": "320x800@1.0"}]
----------------------------------------------------------------------
Ran 11 tests in 20.175s

OK
```

### 3.6 Accessibility checks module (command #4)

`python3 -m unittest dashboard.tests.phase2_accessibility_checks -v` — exit 0. Verbatim test lines and summary:

```text
test_00_no_failures_or_gaps (dashboard.tests.phase2_accessibility_checks.Phase2AccessibilityChecks.test_00_no_failures_or_gaps) ... ok
test_01_static_shell_and_assets (dashboard.tests.phase2_accessibility_checks.Phase2AccessibilityChecks.test_01_static_shell_and_assets) ... ok
test_02_css_and_contrast (dashboard.tests.phase2_accessibility_checks.Phase2AccessibilityChecks.test_02_css_and_contrast) ... ok
test_03_freshness_limitations_and_documents (dashboard.tests.phase2_accessibility_checks.Phase2AccessibilityChecks.test_03_freshness_limitations_and_documents) ... ok
test_04_preflight_q001_q002 (dashboard.tests.phase2_accessibility_checks.Phase2AccessibilityChecks.test_04_preflight_q001_q002) ... ok
test_05_node_wrappers_executed (dashboard.tests.phase2_accessibility_checks.Phase2AccessibilityChecks.test_05_node_wrappers_executed) ... ok
test_06_served_shell_browser_checks (dashboard.tests.phase2_accessibility_checks.Phase2AccessibilityChecks.test_06_served_shell_browser_checks) ... ok
test_07_bytecode_cleanup_is_process_scoped_and_mtime_gated (dashboard.tests.phase2_accessibility_checks.Phase2AccessibilityChecks.test_07_bytecode_cleanup_is_process_scoped_and_mtime_gated) ... ok
Phase 2 accessibility checks: PASS (475 passed, 0 failed, 0 gaps, 0 skipped, 475 total)
  [PASS] browser.served_shell_summary: [{"fail": 0, "name": "desktop1280", "pass": 124, "viewport": "1280x900@1.0"}, {"fail": 0, "name": "zoom200_640", "pass": 124, "viewport": "640x450@2.0"}, {"fail": 0, "name": "reflow320", "pass": 124, "viewport": "320x800@1.0"}]
----------------------------------------------------------------------
Ran 8 tests in 20.219s

OK
```

### 3.7 Full Python suite (command #9)

`python3 -m unittest discover -s dashboard/tests -t . -v` (stdout/stderr redirected to this owned
evidence file for capture) — exit 0. Verbatim final summary:

```text
----------------------------------------------------------------------
Ran 398 tests in 166.816s

OK
```

Complete verbatim captured output (all test lines, summary, and trailing browser evidence output) is
preserved in **Appendix A** below. This run includes the 11-test discovered `test_phase2_accessibility`
wrapper (with the 475 accessibility checks, Node 121/121 execution and Chromium checks), all backend,
contract, security, read-only, cache, SSE, concurrency, performance, fixture and harness suites.

### 3.8 Cleanup verification (command #10)

`ls -la dashboard dashboard/tests dashboard/tests/frontend dashboard/tests/frontend/cases dashboard/tests/frontend/node dashboard/tests/fixtures dashboard/static dashboard/static/css dashboard/static/js dashboard/static/js/views dashboard/evidence`
— exit 0. Observed listings contain only expected source/test/fixture/evidence files and the three
owned evidence files (`phase2-accessibility.md`, `phase2-acceptance.md`,
`w4-remediation-verification.md`) plus unchanged `phase2-performance.md`; **no `__pycache__`
directory, `.pyc` or `.pyo` file is present** in any inspected directory. `dashboard/evidence` listing
after the full-suite capture: `phase2-acceptance.md`, `phase2-accessibility.md`,
`phase2-performance.md`, `w4-remediation-verification.md`.

---

## 4. Write-isolation guard, read boundary and worker-flake remediation evidence (T-057)

T-057 (owned test paths; not modified by T-058) added and verified:

- **Deterministic in-process write-isolation guard:** `RepositoryWriteGuard` in
  `dashboard/tests/test_phase2_concurrency.py`, `test_http_server.py` and `test_phase2_readonly.py`
  installs a process-wide `sys.addaudithook` dispatcher that blocks and records write-capable
  `open`/`os.open` flags and `os.rename`/`os.replace`/`os.remove`/`os.unlink`/`os.rmdir`/`os.mkdir`/
  `os.chmod`/`os.chown`/`os.utime`/`os.truncate`/`os.symlink`/`os.link`/`shutil.rmtree`/`os.mknod`
  targeting the real repository root outside allowed temp roots. Path checks are pure lexical
  (they never read/stat `.opencode`/`.autonomous`/token/secret paths). Guard self-tests in all three
  modules prove write attempts to new repository paths and existing allowlisted files are rejected
  before any file creation/modification, including lexical `.autonomous`/`.opencode` detection.
  Guarded concurrency/HTTP/read-only tests assert zero violations.
- **Race-free snapshot hardening:** `fingerprint_tree()` in all three modules refuses `REPO_ROOT`
  and any root equal to/under/containing it (lexically before `resolve()`) while remaining usable for
  temp roots. Snapshot spies were broadened to record `Path.read_bytes`/`read_text`/`open`,
  `builtins.open`, `io.open`, and `os.lstat`/`stat`/`open`/`scandir`; allowlist negative self-tests
  reject `.opencode`, `.autonomous`, `.env`, `.runtime-token`, traversal and absolute paths.
- **Accurate read-boundary wording:** snapshot/guard helpers inspect only fixed non-secret
  `dashboard/**` source/config/fixture allowlists plus temp-root sentinels. The shared T-006 fixture
  builder reads and copies non-secret source (`orchestration/*`, `.opencode/agents/*.md`,
  `.opencode/plugins/model-lock.ts`, `opencode.json`) read-only into temporary roots and writes
  synthetic tokens there; **no real `.runtime-token`, secret/`.env`/key file, or real `.autonomous`
  project state content is read, stat'ed or modified** by the performance/concurrency/http tests or
  their snapshot/guard helpers. Test names/docstrings were renamed to
  `test_temp_state_changes_sse_and_reads_leave_real_repository_write_free` and
  `test_real_repository_write_free_and_temp_isolation`.
- **Worker-thread baseline flake fixed:** `test_phase2_readonly.SlowClientAndCapTests` now uses
  bounded `wait_until(lambda: self._worker_threads() == [], timeout=3.0)` for the baseline and
  bounded poller-thread teardown instead of an immediate equality check. Fresh stress evidence in
  this session: 3 combined concurrency+readonly+http_server runs (45 tests each, 14.207s / 14.162s /
  13.981s, all `OK`), 20 repeated slow-client invocations in one run (`Ran 20 tests in 21.329s`,
  `OK`), and the full 398-test suite (`Ran 398 tests in 166.816s`, `OK`) with no `baseline_workers`
  failure.
- **Bytecode cleanup and child environment:** T-057 replaced broad recursive `__pycache__` deletion
  in `phase2_accessibility_checks.py` with process-scoped loaded-module mtime-gated cleanup
  (`_remove_generated_bytecode_for`, `test_07_bytecode_cleanup_is_process_scoped_and_mtime_gated`)
  and added a minimal allowlisted `_child_process_env` for accessibility Node/Chromium children.
  This session's cleanup check confirms no dashboard bytecode remains.

---

## 5. Reconciled values, remaining Lows and honest limitations

- **Timing reconciliation:** prior T-056 evidence recorded `389 tests in 165.943s` in
  `phase2-accessibility.md` and `389 tests in 165.977s` in `phase2-acceptance.md`/T-056 result. T-058
  replaces both with the fresh actual full-suite value **`Ran 398 tests in 166.816s` / `OK`**, and
  updates Node (`121 pass`, `duration_ms 1089.288342`), accessibility wrapper (`11 tests in 20.175s`),
  accessibility checks module (`8 tests in 20.219s`), and `PreflightTests` (`3 tests in 0.254s`)
  consistently across `phase2-accessibility.md`, `phase2-acceptance.md` and this file. The T-054
  performance report (`phase2-performance.md`) is unchanged and remains the referenced fresh
  performance evidence (27/27 pass, agents p95 23.115 ms, max 653 initial DOM nodes, >=20 samples,
  2,000 ms polling interval).
- **W4 gen2 review status:** code review PASS and security review PASS (Low advisories only); testing
  review FAIL with two Mid findings (snapshot write-isolation coverage and worker-thread baseline
  flake) plus Low evidence-traceability/timing-mismatch findings. T-057 remediated the Mid findings
  and T-058 records fresh stress/full-suite evidence and reconciles the timing; fresh independent W4
  re-review remains required before Phase 3 (not self-certified).
- **Remaining Low advisories (non-blocking, unowned by T-058):**
  - Redundant `role=status`/`aria-live=polite` on `#connection-status` and `#connection-banner`
    alongside the single verified `#shell-live-region` (W3 UX review / W4; unowned `index.html`/
    `app.mjs`).
  - Older unmodified W1–W3 test modules still duplicate per-module bytecode cleanup helpers,
    including a broad `rglob("__pycache__")` atexit cleanup in `dashboard/tests/test_activity_documents.py`
    (outside T-057/T-058 owned paths); T-057 hardened its owned modules.
  - `dashboard/tests/test_phase2_performance.py` snapshot spy still covers `Path.read_bytes`/`os.lstat`
    only (T-054 unowned by T-057; allowlist validation remains the primary guard), and
    `dashboard/tests/phase2_perf_bench.py` Node harness still lacks the explicit sanitized env helper
    used by T-057's accessibility child processes.
  - Benchmark report limitations string in `phase2_perf_bench.py` still says browser tools were
    absent rather than detected-but-not-driven; `phase2-performance.md` and preflight evidence use
    the accurate wording.
  - Contract parameter-cell parser robustness Low in `test_phase2_contract.py` (free text alongside a
    valid backticked token is ignored) remains unowned by T-058.
- **Tooling limitations (Q-002):** no axe-core/pa11y/Playwright installed; Chromium only (Firefox
  preinstalled but not driven); no human screen-reader/visual/screenshot/manual physical-keyboard
  session (keyboard walkthrough is automated CDP key events); contrast is computed CSS color math;
  frontend performance uses deterministic Node fake DOM, not real browser layout/paint; no real-browser
  end-to-end SSE mutation→DOM timing; Chromium harness retains `--no-sandbox`/local ephemeral CDP
  residual with minimized child environment. No WCAG conformance beyond executed checks is claimed.
- **Accepted redaction residual:** unlabeled non-`ses_` free-text session ids outside keyed context
  and unlabeled 64-hex values outside token context remain as documented in `docs/dashboard-api.md`
  §9.1.1; no general secret-detection overclaim.
- **Deferred verification:** existing orchestration suite/smoke lifecycle/OpenCode agent/config
  checks and strict governance verifiers were not rerun by T-058; no protected/orchestration/config/
  plugin/`.opencode`/`.autonomous` state files were modified (T-058 writes only the three owned
  evidence files plus its required result JSON). Final W8/T-035 regression and Phase 3 deliverables
  remain deferred.
- **Writes in this attempt:** only `dashboard/evidence/w4-remediation-verification.md` (new),
  `dashboard/evidence/phase2-accessibility.md` and `dashboard/evidence/phase2-acceptance.md` were
  edited, plus the required T-058 result JSON under `.autonomous/.../RESULTS/`. No source, test, CSS,
  static, orchestration, `.opencode`, `scripts`, `opencode.json`, `.git` or `.autonomous` state file
  was changed; no bytecode remains.

---

## Appendix A — Verbatim captured full-suite output (command #9)

Command: `python3 -m unittest discover -s dashboard/tests -t . -v` (stdout/stderr captured to this
file; exit code 0). Captured output follows verbatim.

```text
test_2000_event_default_limit_and_limit_100_and_500_structure (dashboard.tests.test_activity_documents.ActivityLargeFixtureTests.test_2000_event_default_limit_and_limit_100_and_500_structure) ... ok
test_before_edge_cursors (dashboard.tests.test_activity_documents.ActivityLargeFixtureTests.test_before_edge_cursors) ... ok
test_cursor_pagination_limit_500_has_no_duplicates_or_gaps (dashboard.tests.test_activity_documents.ActivityLargeFixtureTests.test_cursor_pagination_limit_500_has_no_duplicates_or_gaps) ... ok
test_activity_never_spawns_engine_or_uses_unowned_io (dashboard.tests.test_activity_documents.ActivityValidationAndRedactionTests.test_activity_never_spawns_engine_or_uses_unowned_io) ... ok
test_activity_revision_changes_with_state_and_no_writes (dashboard.tests.test_activity_documents.ActivityValidationAndRedactionTests.test_activity_revision_changes_with_state_and_no_writes) ... ok
test_empty_history_returns_empty_ok_payload_and_revision (dashboard.tests.test_activity_documents.ActivityValidationAndRedactionTests.test_empty_history_returns_empty_ok_payload_and_revision) ... ok
test_invalid_limit_type_before_and_unknown_duplicate_params_400 (dashboard.tests.test_activity_documents.ActivityValidationAndRedactionTests.test_invalid_limit_type_before_and_unknown_duplicate_params_400) ... ok
test_redaction_canaries_in_details_and_non_object_details (dashboard.tests.test_activity_documents.ActivityValidationAndRedactionTests.test_redaction_canaries_in_details_and_non_object_details) ... ok
test_all_listed_documents_serve_with_content_type_derived_label_and_digest (dashboard.tests.test_activity_documents.DocumentsHealthyFixtureTests.test_all_listed_documents_serve_with_content_type_derived_label_and_digest) ... ok
test_documents_list_allowlist_entries_metadata_and_revision (dashboard.tests.test_activity_documents.DocumentsHealthyFixtureTests.test_documents_list_allowlist_entries_metadata_and_revision) ... ok
test_empty_documents_project_and_read_only_no_writes (dashboard.tests.test_activity_documents.DocumentsHealthyFixtureTests.test_empty_documents_project_and_read_only_no_writes) ... ok
test_list_and_get_do_not_write_repository_tree (dashboard.tests.test_activity_documents.DocumentsHealthyFixtureTests.test_list_and_get_do_not_write_repository_tree) ... ok
test_missing_optional_and_task_documents_404 (dashboard.tests.test_activity_documents.DocumentsHealthyFixtureTests.test_missing_optional_and_task_documents_404) ... ok
test_arbitrary_task_files_not_listed_and_unlisted_valid_task_404_without_file (dashboard.tests.test_activity_documents.DocumentsValidationAndHardeningTests.test_arbitrary_task_files_not_listed_and_unlisted_valid_task_404_without_file) ... ok
test_document_size_cap_413_and_sanitized_error (dashboard.tests.test_activity_documents.DocumentsValidationAndHardeningTests.test_document_size_cap_413_and_sanitized_error) ... ok
test_invalid_utf8_document_is_sanitized_unreadable_503_without_partial_content (dashboard.tests.test_activity_documents.DocumentsValidationAndHardeningTests.test_invalid_utf8_document_is_sanitized_unreadable_503_without_partial_content) ... ok
test_markdown_redaction_scrubs_session_ids_token_paths_hashes_and_paths (dashboard.tests.test_activity_documents.DocumentsValidationAndHardeningTests.test_markdown_redaction_scrubs_session_ids_token_paths_hashes_and_paths) ... ok
test_permission_denied_document_is_structured_sanitized_error (dashboard.tests.test_activity_documents.DocumentsValidationAndHardeningTests.test_permission_denied_document_is_structured_sanitized_error) ... ok
test_query_params_rejected_and_revision_changes_with_state (dashboard.tests.test_activity_documents.DocumentsValidationAndHardeningTests.test_query_params_rejected_and_revision_changes_with_state) ... ok
test_raw_state_json_secret_token_and_source_never_served_or_leaked (dashboard.tests.test_activity_documents.DocumentsValidationAndHardeningTests.test_raw_state_json_secret_token_and_source_never_served_or_leaked) ... ok
test_static_ast_no_direct_io_write_process_or_secret_literals (dashboard.tests.test_activity_documents.DocumentsValidationAndHardeningTests.test_static_ast_no_direct_io_write_process_or_secret_literals) ... ok
test_symlink_document_directory_and_project_rejected_or_excluded (dashboard.tests.test_activity_documents.DocumentsValidationAndHardeningTests.test_symlink_document_directory_and_project_rejected_or_excluded) ... ok
test_traversal_encoded_nul_backslash_absolute_duplicate_and_unknown_rejected (dashboard.tests.test_activity_documents.DocumentsValidationAndHardeningTests.test_traversal_encoded_nul_backslash_absolute_duplicate_and_unknown_rejected) ... ok
test_unknown_and_symlinked_project_and_corrupt_state_errors (dashboard.tests.test_activity_documents.DocumentsValidationAndHardeningTests.test_unknown_and_symlinked_project_and_corrupt_state_errors) ... ok
test_blockers_approvals_findings_variant_is_structured_and_valid (dashboard.tests.test_fixtures.CanaryAndRichVariantTests.test_blockers_approvals_findings_variant_is_structured_and_valid) ... ok
test_canary_fixture_exposes_canaries_in_state_and_safe_token (dashboard.tests.test_fixtures.CanaryAndRichVariantTests.test_canary_fixture_exposes_canaries_in_state_and_safe_token) ... ok
test_migrations_variant_validates_and_reports_version_two (dashboard.tests.test_fixtures.CanaryAndRichVariantTests.test_migrations_variant_validates_and_reports_version_two) ... ok
test_no_plan_empty_history_and_empty_delegations_variants (dashboard.tests.test_fixtures.CanaryAndRichVariantTests.test_no_plan_empty_history_and_empty_delegations_variants) ... ok
test_open_model_violation_variant_is_detected_by_real_orchctl (dashboard.tests.test_fixtures.CanaryAndRichVariantTests.test_open_model_violation_variant_is_detected_by_real_orchctl) ... ok
test_review_scopes_variant_covers_versions_generations_rounds (dashboard.tests.test_fixtures.CanaryAndRichVariantTests.test_review_scopes_variant_covers_versions_generations_rounds) ... ok
test_test_gates_runs_in_isolated_t001_t002_t003_workspace (dashboard.tests.test_fixtures.DecoupledGatesStandaloneTests.test_test_gates_runs_in_isolated_t001_t002_t003_workspace) ... ok
test_corrupt_and_missing_variants (dashboard.tests.test_fixtures.DegradedVariantTests.test_corrupt_and_missing_variants) ... ok
test_symlink_variants_are_detected_and_rejected (dashboard.tests.test_fixtures.DegradedVariantTests.test_symlink_variants_are_detected_and_rejected) ... ok
test_unreadable_variants_record_mode_and_degrade_when_non_root (dashboard.tests.test_fixtures.DegradedVariantTests.test_unreadable_variants_record_mode_and_degrade_when_non_root) ... ok
test_engine_prerequisites_copied_with_synthetic_0600_token (dashboard.tests.test_fixtures.EngineAndHealthyFixtureTests.test_engine_prerequisites_copied_with_synthetic_0600_token) ... ok
test_fixture_build_and_real_validate_do_not_modify_repository_files (dashboard.tests.test_fixtures.EngineAndHealthyFixtureTests.test_fixture_build_and_real_validate_do_not_modify_repository_files) ... ok
test_healthy_fixture_layout_evidence_and_store_integration (dashboard.tests.test_fixtures.EngineAndHealthyFixtureTests.test_healthy_fixture_layout_evidence_and_store_integration) ... ok
test_healthy_fixture_real_orchctl_validate_and_recover (dashboard.tests.test_fixtures.EngineAndHealthyFixtureTests.test_healthy_fixture_real_orchctl_validate_and_recover) ... ok
test_blockers_approvals_findings_variant_cross_phase_global_blockers (dashboard.tests.test_fixtures.FixtureGateIntegrationTests.test_blockers_approvals_findings_variant_cross_phase_global_blockers) ... ok
test_healthy_fixture_scope_summaries_and_completed_task_pending_gate (dashboard.tests.test_fixtures.FixtureGateIntegrationTests.test_healthy_fixture_scope_summaries_and_completed_task_pending_gate) ... ok
test_review_scopes_variant_dimensions_and_effective_blockers (dashboard.tests.test_fixtures.FixtureGateIntegrationTests.test_review_scopes_variant_dimensions_and_effective_blockers) ... ok
test_large_fixture_counts_statuses_and_evidence (dashboard.tests.test_fixtures.LargeFixtureAndScaleJsonTests.test_large_fixture_counts_statuses_and_evidence) ... ok
test_large_fixture_real_orchctl_validate_and_recover (dashboard.tests.test_fixtures.LargeFixtureAndScaleJsonTests.test_large_fixture_real_orchctl_validate_and_recover) ... ok
test_scale_json_is_deterministic_and_matches_python_fixture (dashboard.tests.test_fixtures.LargeFixtureAndScaleJsonTests.test_scale_json_is_deterministic_and_matches_python_fixture) ... ok
test_lock_variants_are_structured_and_safe_for_store (dashboard.tests.test_fixtures.LockVariantTests.test_lock_variants_are_structured_and_safe_for_store) ... ok
test_plan_approve_parity_global_old_plan_blocker_then_clean_pass (dashboard.tests.test_fixtures.OrchctlGateParityTests.test_plan_approve_parity_global_old_plan_blocker_then_clean_pass) ... ok
test_project_accept_parity_global_blocker_overrides_scoped_final_pass (dashboard.tests.test_fixtures.OrchctlGateParityTests.test_project_accept_parity_global_blocker_overrides_scoped_final_pass) ... ok
test_wave_accept_parity_old_generation_blocker_then_pass (dashboard.tests.test_fixtures.OrchctlGateParityTests.test_wave_accept_parity_old_generation_blocker_then_pass) ... ok
test_collect_preflight_structure_and_q_evidence (dashboard.tests.test_fixtures.PreflightTests.test_collect_preflight_structure_and_q_evidence) ... ok
test_preflight_cli_exits_zero_and_writes_nothing (dashboard.tests.test_fixtures.PreflightTests.test_preflight_cli_exits_zero_and_writes_nothing) ... ok
test_preflight_source_has_no_write_or_network_operations (dashboard.tests.test_fixtures.PreflightTests.test_preflight_source_has_no_write_or_network_operations) ... ok
test_no_default_and_repository_targets_are_rejected_without_writes (dashboard.tests.test_fixtures.ScaleFixtureWriterGuardTests.test_no_default_and_repository_targets_are_rejected_without_writes) ... ok
test_symlink_to_repository_fixture_is_rejected (dashboard.tests.test_fixtures.ScaleFixtureWriterGuardTests.test_symlink_to_repository_fixture_is_rejected) ... ok
test_temp_path_export_writes_only_inside_temp_root (dashboard.tests.test_fixtures.ScaleFixtureWriterGuardTests.test_temp_path_export_writes_only_inside_temp_root) ... ok
test_twenty_projects_root_is_valid_and_listable (dashboard.tests.test_fixtures.TwentyProjectsTests.test_twenty_projects_root_is_valid_and_listable) ... ok
test_custom_thresholds_boundaries_and_reporting (dashboard.tests.test_freshness.BoundaryAndClockTests.test_custom_thresholds_boundaries_and_reporting) ... ok
test_future_timestamp_clock_skew_is_active_with_skew_reason (dashboard.tests.test_freshness.BoundaryAndClockTests.test_future_timestamp_clock_skew_is_active_with_skew_reason) ... ok
test_injected_clock_changes_state_without_wall_clock (dashboard.tests.test_freshness.BoundaryAndClockTests.test_injected_clock_changes_state_without_wall_clock) ... ok
test_invalid_thresholds_raise_value_error_without_mutation (dashboard.tests.test_freshness.BoundaryAndClockTests.test_invalid_thresholds_raise_value_error_without_mutation) ... ok
test_now_inputs_timezone_normalization_and_invalid_now (dashboard.tests.test_freshness.BoundaryAndClockTests.test_now_inputs_timezone_normalization_and_invalid_now) ... ok
test_ttl_boundaries_are_deterministic_default (dashboard.tests.test_freshness.BoundaryAndClockTests.test_ttl_boundaries_are_deterministic_default) ... ok
test_evidence_timestamp_is_max_across_all_five_sources (dashboard.tests.test_freshness.EvidenceSourceTests.test_evidence_timestamp_is_max_across_all_five_sources) ... ok
test_max_evidence_flips_stale_to_active (dashboard.tests.test_freshness.EvidenceSourceTests.test_max_evidence_flips_stale_to_active) ... ok
test_missing_and_all_invalid_timestamps_yield_unknown (dashboard.tests.test_freshness.EvidenceSourceTests.test_missing_and_all_invalid_timestamps_yield_unknown) ... ok
test_non_in_progress_evidence_and_timestamp_fallback_rules (dashboard.tests.test_freshness.EvidenceSourceTests.test_non_in_progress_evidence_and_timestamp_fallback_rules) ... ok
test_non_matching_and_invalid_source_records_are_ignored (dashboard.tests.test_freshness.EvidenceSourceTests.test_non_matching_and_invalid_source_records_are_ignored) ... ok
test_project_updated_at_preference_and_fallback (dashboard.tests.test_freshness.EvidenceSourceTests.test_project_updated_at_preference_and_fallback) ... ok
test_blockers_approvals_findings_variant_precedence (dashboard.tests.test_freshness.FixtureIntegrationTests.test_blockers_approvals_findings_variant_precedence) ... ok
test_empty_delegations_variant_in_progress_missing_session (dashboard.tests.test_freshness.FixtureIntegrationTests.test_empty_delegations_variant_in_progress_missing_session) ... ok
test_healthy_fixture_matrix_evidence_and_summary (dashboard.tests.test_freshness.FixtureIntegrationTests.test_healthy_fixture_matrix_evidence_and_summary) ... ok
test_large_fixture_matches_scale_fixture_freshness (dashboard.tests.test_freshness.FixtureIntegrationTests.test_large_fixture_matches_scale_fixture_freshness) ... ok
test_open_model_violation_variant_blocks_referenced_task (dashboard.tests.test_freshness.FixtureIntegrationTests.test_open_model_violation_variant_blocks_referenced_task) ... ok
test_completed_task_delegates_to_gates_provider (dashboard.tests.test_freshness.GateInterplayTests.test_completed_task_delegates_to_gates_provider) ... ok
test_completed_task_missing_wave_is_unknown (dashboard.tests.test_freshness.GateInterplayTests.test_completed_task_missing_wave_is_unknown) ... ok
test_real_gates_scoping_interplay (dashboard.tests.test_freshness.GateInterplayTests.test_real_gates_scoping_interplay) ... ok
test_stage_review_precedence_and_terminal_states (dashboard.tests.test_freshness.GateInterplayTests.test_stage_review_precedence_and_terminal_states) ... ok
test_summary_precomputes_gate_scopes_once (dashboard.tests.test_freshness.GateInterplayTests.test_summary_precomputes_gate_scopes_once) ... ok
test_in_progress_never_active_without_session_clean_model_or_fresh_evidence (dashboard.tests.test_freshness.ModelAndViolationTests.test_in_progress_never_active_without_session_clean_model_or_fresh_evidence) ... ok
test_status_mismatch_violation_precedence (dashboard.tests.test_freshness.ModelAndViolationTests.test_status_mismatch_violation_precedence) ... ok
test_all_nine_states_and_trigger_matrix (dashboard.tests.test_freshness.StateMatrixTests.test_all_nine_states_and_trigger_matrix) ... ok
test_freshness_module_imports_gates_and_has_no_io_or_wall_clock (dashboard.tests.test_freshness.StaticContractTests.test_freshness_module_imports_gates_and_has_no_io_or_wall_clock) ... ok
test_output_shape_constants_and_exact_states (dashboard.tests.test_freshness.StaticContractTests.test_output_shape_constants_and_exact_states) ... ok
test_list_tasks_mapping_snapshot_aliases_and_purity (dashboard.tests.test_freshness.SummaryAndContractTests.test_list_tasks_mapping_snapshot_aliases_and_purity) ... ok
test_summary_counts_all_nine_states (dashboard.tests.test_freshness.SummaryAndContractTests.test_summary_counts_all_nine_states) ... ok
test_summary_empty_state_and_custom_thresholds (dashboard.tests.test_freshness.SummaryAndContractTests.test_summary_empty_state_and_custom_thresholds) ... ok
test_thresholds_output_is_independent_copy (dashboard.tests.test_freshness.SummaryAndContractTests.test_thresholds_output_is_independent_copy) ... ok
test_requested_approval_detection_and_precedence (dashboard.tests.test_freshness.WaitingAndPrecedenceTests.test_requested_approval_detection_and_precedence) ... ok
test_unknown_and_precedence_matrix (dashboard.tests.test_freshness.WaitingAndPrecedenceTests.test_unknown_and_precedence_matrix) ... ok
test_wave_pending_awaiting_dependencies_variants (dashboard.tests.test_freshness.WaitingAndPrecedenceTests.test_wave_pending_awaiting_dependencies_variants) ... ok
test_browser_harness_html_has_no_inline_or_external_resources (dashboard.tests.test_frontend_harness.FrontendStaticAndNodeTests.test_browser_harness_html_has_no_inline_or_external_resources) ... ok
test_fixture_loader_and_testkit_are_zero_dependency_and_allowlisted (dashboard.tests.test_frontend_harness.FrontendStaticAndNodeTests.test_fixture_loader_and_testkit_are_zero_dependency_and_allowlisted) ... ok
test_fixture_loader_node_fs_and_browser_fetch_branches (dashboard.tests.test_frontend_harness.FrontendStaticAndNodeTests.test_fixture_loader_node_fs_and_browser_fetch_branches) ... ok
test_node_runner_executes_discovered_cases_and_reports_counts (dashboard.tests.test_frontend_harness.FrontendStaticAndNodeTests.test_node_runner_executes_discovered_cases_and_reports_counts) ... ok
test_node_runner_executes_node_wrappers_when_present (dashboard.tests.test_frontend_harness.FrontendStaticAndNodeTests.test_node_runner_executes_node_wrappers_when_present) ... ok
test_node_runner_requires_node_20_contract_when_available (dashboard.tests.test_frontend_harness.FrontendStaticAndNodeTests.test_node_runner_requires_node_20_contract_when_available) ... ok
test_node_syntax_checks_when_available (dashboard.tests.test_frontend_harness.FrontendStaticAndNodeTests.test_node_syntax_checks_when_available) ... ok
test_invalid_fixture_allowlist_rejected (dashboard.tests.test_frontend_harness.HarnessConfigTests.test_invalid_fixture_allowlist_rejected) ... ok
test_loopback_only_and_port_validation (dashboard.tests.test_frontend_harness.HarnessConfigTests.test_loopback_only_and_port_validation) ... ok
test_allowed_assets_served_with_mime_and_security_headers (dashboard.tests.test_frontend_harness.HarnessServerTests.test_allowed_assets_served_with_mime_and_security_headers) ... ok
test_head_returns_headers_without_body (dashboard.tests.test_frontend_harness.HarnessServerTests.test_head_returns_headers_without_body) ... ok
test_host_validation_loopback_only (dashboard.tests.test_frontend_harness.HarnessServerTests.test_host_validation_loopback_only) ... ok
test_log_sanitizer_redacts_canaries_controls_and_queries (dashboard.tests.test_frontend_harness.HarnessServerTests.test_log_sanitizer_redacts_canaries_controls_and_queries) ... ok
test_manifest_discovery_lists_only_valid_regular_cases (dashboard.tests.test_frontend_harness.HarnessServerTests.test_manifest_discovery_lists_only_valid_regular_cases) ... ok
test_negative_paths_reject_traversal_symlink_secret_and_listing (dashboard.tests.test_frontend_harness.HarnessServerTests.test_negative_paths_reject_traversal_symlink_secret_and_listing) ... ok
test_no_writes_during_requests (dashboard.tests.test_frontend_harness.HarnessServerTests.test_no_writes_during_requests) ... ok
test_only_get_and_head_allowed (dashboard.tests.test_frontend_harness.HarnessServerTests.test_only_get_and_head_allowed) ... ok
test_origin_validation_same_origin_only (dashboard.tests.test_frontend_harness.HarnessServerTests.test_origin_validation_same_origin_only) ... ok
test_query_is_ignored_and_stripped_redacted_from_logs (dashboard.tests.test_frontend_harness.HarnessServerTests.test_query_is_ignored_and_stripped_redacted_from_logs) ... ok
test_raw_nul_and_control_byte_paths_rejected (dashboard.tests.test_frontend_harness.HarnessServerTests.test_raw_nul_and_control_byte_paths_rejected) ... ok
test_server_binds_ephemeral_loopback_and_prints_url (dashboard.tests.test_frontend_harness.HarnessServerTests.test_server_binds_ephemeral_loopback_and_prints_url) ... ok
test_unknown_route_is_404_with_headers (dashboard.tests.test_frontend_harness.HarnessServerTests.test_unknown_route_is_404_with_headers) ... ok
test_real_repository_negative_paths_and_allowed_fixture (dashboard.tests.test_frontend_harness.HarnessSymlinkAndRealRepoNegativeTests.test_real_repository_negative_paths_and_allowed_fixture) ... ok
test_symlinked_allowlisted_fixture_is_rejected (dashboard.tests.test_frontend_harness.HarnessSymlinkAndRealRepoNegativeTests.test_symlinked_allowlisted_fixture_is_rejected) ... ok
test_blocking_severities_and_required_dimensions_come_from_config (dashboard.tests.test_gates.GateScopingTests.test_blocking_severities_and_required_dimensions_come_from_config) ... ok
test_execution_pass_ignores_old_generation_and_resolved_findings (dashboard.tests.test_gates.GateScopingTests.test_execution_pass_ignores_old_generation_and_resolved_findings) ... ok
test_execution_scope_wave_generation_and_wave_wide_effective_findings (dashboard.tests.test_gates.GateScopingTests.test_execution_scope_wave_generation_and_wave_wide_effective_findings) ... ok
test_final_scope_round_pass_precedence_and_global_blockers (dashboard.tests.test_gates.GateScopingTests.test_final_scope_round_pass_precedence_and_global_blockers) ... ok
test_finding_projections_are_redacted_counts_accurate_and_inputs_untouched (dashboard.tests.test_gates.GateScopingTests.test_finding_projections_are_redacted_counts_accurate_and_inputs_untouched) ... ok
test_missing_and_fail_dimension_statuses_and_precedence (dashboard.tests.test_gates.GateScopingTests.test_missing_and_fail_dimension_statuses_and_precedence) ... ok
test_planning_all_required_pass_but_global_open_blocker_fails (dashboard.tests.test_gates.GateScopingTests.test_planning_all_required_pass_but_global_open_blocker_fails) ... ok
test_planning_scope_current_plan_version_and_global_effective_blockers (dashboard.tests.test_gates.GateScopingTests.test_planning_scope_current_plan_version_and_global_effective_blockers) ... ok
test_review_gate_summary_dispatcher_and_purity (dashboard.tests.test_gates.GateScopingTests.test_review_gate_summary_dispatcher_and_purity) ... ok
test_summarize_gates_all_scopes_wave_order_and_no_plan (dashboard.tests.test_gates.GateScopingTests.test_summarize_gates_all_scopes_wave_order_and_no_plan) ... ok
test_completed_task_wave_with_missing_reviews_is_pending (dashboard.tests.test_gates.WavePendingRequiredGateTests.test_completed_task_wave_with_missing_reviews_is_pending) ... ok
test_gate_summary_parameter_forms_and_unknown_wave (dashboard.tests.test_gates.WavePendingRequiredGateTests.test_gate_summary_parameter_forms_and_unknown_wave) ... ok
test_wave_pending_true_for_missing_failed_and_effective_blockers (dashboard.tests.test_gates.WavePendingRequiredGateTests.test_wave_pending_true_for_missing_failed_and_effective_blockers) ... ok
test_health_mutation_between_engine_calls_retries_one_consistent_revision (dashboard.tests.test_health_api.HealthCompositionRaceTests.test_health_mutation_between_engine_calls_retries_one_consistent_revision) ... ok
test_health_persistent_mismatch_returns_structured_transient_503 (dashboard.tests.test_health_api.HealthCompositionRaceTests.test_health_persistent_mismatch_returns_structured_transient_503) ... ok
test_health_reloads_snapshot_when_state_changes_between_load_and_adapter (dashboard.tests.test_health_api.HealthCompositionRaceTests.test_health_reloads_snapshot_when_state_changes_between_load_and_adapter) ... ok
test_health_retries_when_input_fingerprint_changes_between_engine_calls (dashboard.tests.test_health_api.HealthCompositionRaceTests.test_health_retries_when_input_fingerprint_changes_between_engine_calls) ... ok
test_blockers_approvals_findings_freshness_next_actions_and_redaction (dashboard.tests.test_health_api.HealthDegradedAndErrorTests.test_blockers_approvals_findings_freshness_next_actions_and_redaction) ... ok
test_engine_degraded_and_malformed_output_are_sanitized_503 (dashboard.tests.test_health_api.HealthDegradedAndErrorTests.test_engine_degraded_and_malformed_output_are_sanitized_503) ... ok
test_lock_missing_absent_0444_symlink_and_nonregular_no_spawn_or_write (dashboard.tests.test_health_api.HealthDegradedAndErrorTests.test_lock_missing_absent_0444_symlink_and_nonregular_no_spawn_or_write) ... ok
test_timeout_errors_are_sanitized_and_never_cached_while_success_is_cached (dashboard.tests.test_health_api.HealthDegradedAndErrorTests.test_timeout_errors_are_sanitized_and_never_cached_while_success_is_cached) ... ok
test_unknown_path_like_symlink_and_corrupt_errors_never_spawn (dashboard.tests.test_health_api.HealthDegradedAndErrorTests.test_unknown_path_like_symlink_and_corrupt_errors_never_spawn) ... ok
test_validation_errors_and_model_consistency_mismatch_return_200_degraded (dashboard.tests.test_health_api.HealthDegradedAndErrorTests.test_validation_errors_and_model_consistency_mismatch_return_200_degraded) ... ok
test_health_cache_warm_reuse_and_revision_change_invalidates (dashboard.tests.test_health_api.HealthHealthyTests.test_health_cache_warm_reuse_and_revision_change_invalidates) ... ok
test_healthy_exact_fields_warnings_next_actions_freshness_cache_metadata (dashboard.tests.test_health_api.HealthHealthyTests.test_healthy_exact_fields_warnings_next_actions_freshness_cache_metadata) ... ok
test_healthy_parity_with_real_copied_orchctl_no_session_required (dashboard.tests.test_health_api.HealthHealthyTests.test_healthy_parity_with_real_copied_orchctl_no_session_required) ... ok
test_health_output_redacts_canary_state_adapter_and_next_action_values (dashboard.tests.test_health_api.HealthRedactionTests.test_health_output_redacts_canary_state_adapter_and_next_action_values) ... ok
test_concurrent_multi_project_misses_obey_global_semaphore_and_reap_processes (dashboard.tests.test_health_cache.HealthCacheConcurrencyTests.test_concurrent_multi_project_misses_obey_global_semaphore_and_reap_processes) ... ok
test_per_project_debounce_isolated_and_revision_change_not_debounced (dashboard.tests.test_health_cache.HealthCacheConcurrencyTests.test_per_project_debounce_isolated_and_revision_change_not_debounced) ... ok
test_cold_warm_ttl_expiry_and_engine_metadata (dashboard.tests.test_health_cache.HealthCacheMetadataTests.test_cold_warm_ttl_expiry_and_engine_metadata) ... ok
test_degraded_status_not_cached_and_converges_without_state_mutation (dashboard.tests.test_health_cache.HealthCacheMetadataTests.test_degraded_status_not_cached_and_converges_without_state_mutation) ... ok
test_fingerprint_invalidation_on_metadata_changes_without_state_revision_change (dashboard.tests.test_health_cache.HealthCacheMetadataTests.test_fingerprint_invalidation_on_metadata_changes_without_state_revision_change) ... ok
test_real_orchctl_state_sync_transient_not_cached_and_converges_after_render (dashboard.tests.test_health_cache.HealthCacheMetadataTests.test_real_orchctl_state_sync_transient_not_cached_and_converges_after_render) ... ok
test_timeout_not_cached_and_converges_next_request (dashboard.tests.test_health_cache.HealthCacheMetadataTests.test_timeout_not_cached_and_converges_next_request) ... ok
test_busy_port_reports_sanitized_error (dashboard.tests.test_http_server.CliLifecycleTests.test_busy_port_reports_sanitized_error) ... ok
test_graceful_shutdown_helper_and_signal_handler (dashboard.tests.test_http_server.CliLifecycleTests.test_graceful_shutdown_helper_and_signal_handler) ... dashboard: GET /api/health 200
ok
test_no_project_flag_and_config_defaults (dashboard.tests.test_http_server.CliLifecycleTests.test_no_project_flag_and_config_defaults) ... usage: python3 -B -m dashboard.server [-h] [--port PORT] [--host HOST]
python3 -B -m dashboard.server: error: unrecognized arguments: --project demo
ok
test_non_loopback_host_and_invalid_port_refused (dashboard.tests.test_http_server.CliLifecycleTests.test_non_loopback_host_and_invalid_port_refused) ... ok
test_health_project_count_guard_isolated (dashboard.tests.test_http_server.HealthProjectCountHttpTests.test_health_project_count_guard_isolated) ... ok
test_health_project_count_lightweight_matches_list_projects (dashboard.tests.test_http_server.HealthProjectCountHttpTests.test_health_project_count_lightweight_matches_list_projects) ... ok
test_injected_500_and_dashboard_error_envelopes_and_logs_sanitized (dashboard.tests.test_http_server.HttpLimitsAndErrorsTests.test_injected_500_and_dashboard_error_envelopes_and_logs_sanitized) ... ok
test_worker_cap_and_slow_client_timeouts (dashboard.tests.test_http_server.HttpLimitsAndErrorsTests.test_worker_cap_and_slow_client_timeouts) ... ok
test_api_etag_changes_after_state_change_never_stale (dashboard.tests.test_http_server.HttpRouteContractTests.test_api_etag_changes_after_state_change_never_stale) ... ok
test_fingerprint_tree_refuses_repository_root_and_allows_temp_root (dashboard.tests.test_http_server.HttpRouteContractTests.test_fingerprint_tree_refuses_repository_root_and_allows_temp_root) ... ok
test_health_and_head_etag_behavior (dashboard.tests.test_http_server.HttpRouteContractTests.test_health_and_head_etag_behavior) ... ok
test_phase2_json_endpoints_contract_and_no_writes (dashboard.tests.test_http_server.HttpRouteContractTests.test_phase2_json_endpoints_contract_and_no_writes) ... ok
test_real_repository_write_free_and_temp_isolation (dashboard.tests.test_http_server.HttpRouteContractTests.test_real_repository_write_free_and_temp_isolation)
Read routes produce zero in-process repo writes; temp root is stable. ... ok
test_stable_snapshot_allowlist_rejects_forbidden_paths_before_reads (dashboard.tests.test_http_server.HttpRouteContractTests.test_stable_snapshot_allowlist_rejects_forbidden_paths_before_reads) ... ok
test_stable_snapshot_never_reads_secret_or_mutable_roots (dashboard.tests.test_http_server.HttpRouteContractTests.test_stable_snapshot_never_reads_secret_or_mutable_roots) ... ok
test_host_and_origin_validation (dashboard.tests.test_http_server.HttpTransportSecurityTests.test_host_and_origin_validation) ... ok
test_request_limits_malformed_targets_and_content_type (dashboard.tests.test_http_server.HttpTransportSecurityTests.test_request_limits_malformed_targets_and_content_type) ... ok
test_static_serving_mime_symlink_traversal_and_cache (dashboard.tests.test_http_server.HttpTransportSecurityTests.test_static_serving_mime_symlink_traversal_and_cache) ... ok
test_canonical_json_and_error_envelope_scrubbing (dashboard.tests.test_http_server.RouteRegistryTests.test_canonical_json_and_error_envelope_scrubbing) ... ok
test_phase3_good_registration_and_fail_visible_broken_modules (dashboard.tests.test_http_server.RouteRegistryTests.test_phase3_good_registration_and_fail_visible_broken_modules) ... ok
test_route_specs_phase2_allowlist_and_phase_filtered_views (dashboard.tests.test_http_server.RouteRegistryTests.test_route_specs_phase2_allowlist_and_phase_filtered_views) ... ok
test_sse_headers_head_no_subscription_cap_and_cleanup (dashboard.tests.test_http_server.SseHttpIntegrationTests.test_sse_headers_head_no_subscription_cap_and_cleanup) ... ok
test_sse_write_timeout_marks_and_unsubscribes_and_head_no_subscribe (dashboard.tests.test_http_server.SseHttpIntegrationTests.test_sse_write_timeout_marks_and_unsubscribes_and_head_no_subscribe) ... ok
test_project_count_missing_and_unsafe_projects_root (dashboard.tests.test_http_server.StoreProjectCountTests.test_project_count_missing_and_unsafe_projects_root) ... ok
test_project_ids_and_count_match_list_projects_without_reads (dashboard.tests.test_http_server.StoreProjectCountTests.test_project_ids_and_count_match_list_projects_without_reads) ... ok
test_catalog_mapping_all_29_agents_zero_usage_and_response (dashboard.tests.test_model_lock_agents_delegations.AgentsApiTests.test_catalog_mapping_all_29_agents_zero_usage_and_response) ... ok
test_missing_corrupt_and_malformed_catalog_return_structured_degraded (dashboard.tests.test_model_lock_agents_delegations.AgentsApiTests.test_missing_corrupt_and_malformed_catalog_return_structured_degraded) ... ok
test_planner_roles_recovery_alternatives_and_canary_redaction (dashboard.tests.test_model_lock_agents_delegations.AgentsApiTests.test_planner_roles_recovery_alternatives_and_canary_redaction) ... ok
test_usage_joins_tasks_overrides_reviews_delegations_observations_activity (dashboard.tests.test_model_lock_agents_delegations.AgentsApiTests.test_usage_joins_tasks_overrides_reviews_delegations_observations_activity) ... ok
test_delegations_canary_redaction_and_no_secret_paths (dashboard.tests.test_model_lock_agents_delegations.DelegationsApiTests.test_delegations_canary_redaction_and_no_secret_paths) ... ok
test_empty_delegations_and_missing_lock_return_empty_ok (dashboard.tests.test_model_lock_agents_delegations.DelegationsApiTests.test_empty_delegations_and_missing_lock_return_empty_ok) ... ok
test_healthy_flat_chronology_labels_tree_note_and_response (dashboard.tests.test_model_lock_agents_delegations.DelegationsApiTests.test_healthy_flat_chronology_labels_tree_note_and_response) ... ok
test_review_id_derivation_non_ses_labels_tree_cycles_and_ordering (dashboard.tests.test_model_lock_agents_delegations.DelegationsApiTests.test_review_id_derivation_non_ses_labels_tree_cycles_and_ordering) ... ok
test_static_no_secret_io_and_no_duplicated_consistency_logic (dashboard.tests.test_model_lock_agents_delegations.ErrorsAndStaticTests.test_static_no_secret_io_and_no_duplicated_consistency_logic) ... ok
test_unknown_invalid_secret_and_corrupt_project_errors_all_endpoints (dashboard.tests.test_model_lock_agents_delegations.ErrorsAndStaticTests.test_unknown_invalid_secret_and_corrupt_project_errors_all_endpoints) ... ok
test_adapter_lock_unavailable_and_timeout_fail_structured_no_writes (dashboard.tests.test_model_lock_agents_delegations.ModelLockApiTests.test_adapter_lock_unavailable_and_timeout_fail_structured_no_writes) ... ok
test_canary_redaction_omits_token_hash_path_and_session_ids (dashboard.tests.test_model_lock_agents_delegations.ModelLockApiTests.test_canary_redaction_omits_token_hash_path_and_session_ids) ... ok
test_drift_fixtures_parity_migrations_and_open_violation (dashboard.tests.test_model_lock_agents_delegations.ModelLockApiTests.test_drift_fixtures_parity_migrations_and_open_violation) ... ok
test_healthy_contract_fields_parity_redaction_and_response (dashboard.tests.test_model_lock_agents_delegations.ModelLockApiTests.test_healthy_contract_fields_parity_redaction_and_response) ... ok
test_missing_lock_returns_degraded_unknown_structured_state (dashboard.tests.test_model_lock_agents_delegations.ModelLockApiTests.test_missing_lock_returns_degraded_unknown_structured_state) ... ok
test_persistent_revision_mismatch_returns_structured_transient_503 (dashboard.tests.test_model_lock_agents_delegations.ModelLockApiTests.test_persistent_revision_mismatch_returns_structured_transient_503) ... ok
test_reloads_snapshot_when_state_changes_between_load_and_adapter (dashboard.tests.test_model_lock_agents_delegations.ModelLockApiTests.test_reloads_snapshot_when_state_changes_between_load_and_adapter) ... ok
test_retries_when_input_fingerprint_changes_between_snapshot_and_adapter (dashboard.tests.test_model_lock_agents_delegations.ModelLockApiTests.test_retries_when_input_fingerprint_changes_between_snapshot_and_adapter) ... ok
test_fingerprint_never_reads_config_catalog_agent_plugin_or_opencode_content (dashboard.tests.test_orchctl_adapter.AdapterStaticContractTests.test_fingerprint_never_reads_config_catalog_agent_plugin_or_opencode_content) ... ok
test_instrumented_adapter_never_accesses_token_or_secret_paths (dashboard.tests.test_orchctl_adapter.AdapterStaticContractTests.test_instrumented_adapter_never_accesses_token_or_secret_paths) ... ok
test_invalid_subcommand_and_project_id_never_spawn (dashboard.tests.test_orchctl_adapter.AdapterStaticContractTests.test_invalid_subcommand_and_project_id_never_spawn) ... ok
test_only_validate_recover_status_allowed_and_fixed_argv (dashboard.tests.test_orchctl_adapter.AdapterStaticContractTests.test_only_validate_recover_status_allowed_and_fixed_argv) ... ok
test_static_ast_audit_no_direct_token_or_secret_file_open (dashboard.tests.test_orchctl_adapter.AdapterStaticContractTests.test_static_ast_audit_no_direct_token_or_secret_file_open) ... ok
test_cache_hit_ttl_expiry_and_transient_validation_not_cached (dashboard.tests.test_orchctl_adapter.CacheAndFingerprintTests.test_cache_hit_ttl_expiry_and_transient_validation_not_cached) ... ok
test_degraded_status_not_cached_and_repaired_result_observed_next_request (dashboard.tests.test_orchctl_adapter.CacheAndFingerprintTests.test_degraded_status_not_cached_and_repaired_result_observed_next_request) ... ok
test_fingerprint_invalidation_on_state_config_agent_plugin_opencode_changes (dashboard.tests.test_orchctl_adapter.CacheAndFingerprintTests.test_fingerprint_invalidation_on_state_config_agent_plugin_opencode_changes) ... ok
test_state_sync_transient_error_repaired_is_observed_next_request (dashboard.tests.test_orchctl_adapter.CacheAndFingerprintTests.test_state_sync_transient_error_repaired_is_observed_next_request) ... ok
test_state_sync_transient_validation_error_is_not_debounced_or_ttl_cached (dashboard.tests.test_orchctl_adapter.CacheAndFingerprintTests.test_state_sync_transient_validation_error_is_not_debounced_or_ttl_cached) ... ok
test_symlink_fingerprint_inputs_rejected_safely_without_spawn (dashboard.tests.test_orchctl_adapter.CacheAndFingerprintTests.test_symlink_fingerprint_inputs_rejected_safely_without_spawn) ... ok
test_semaphore_caps_concurrency_at_two_and_returns_structured_503 (dashboard.tests.test_orchctl_adapter.ConcurrencyTests.test_semaphore_caps_concurrency_at_two_and_returns_structured_503) ... ok
test_single_flight_same_cache_key_spawns_once (dashboard.tests.test_orchctl_adapter.ConcurrencyTests.test_single_flight_same_cache_key_spawns_once) ... ok
test_0444_nonwritable_lock_rejected_even_as_root_no_spawn_or_write (dashboard.tests.test_orchctl_adapter.LockPrecheckTests.test_0444_nonwritable_lock_rejected_even_as_root_no_spawn_or_write) ... ok
test_absent_lock_returns_degraded_with_zero_spawn_create_or_write (dashboard.tests.test_orchctl_adapter.LockPrecheckTests.test_absent_lock_returns_degraded_with_zero_spawn_create_or_write) ... ok
test_autonomous_missing_or_symlink_lock_unavailable (dashboard.tests.test_orchctl_adapter.LockPrecheckTests.test_autonomous_missing_or_symlink_lock_unavailable) ... ok
test_symlink_nonregular_unreadable_lock_rejected_without_spawn (dashboard.tests.test_orchctl_adapter.LockPrecheckTests.test_symlink_nonregular_unreadable_lock_rejected_without_spawn) ... ok
test_model_consistency_parity_with_direct_copied_orchctl_status (dashboard.tests.test_orchctl_adapter.ParityTests.test_model_consistency_parity_with_direct_copied_orchctl_status) ... ok
test_fingerprint_input_mutation_during_subprocess_retries_under_new_fingerprint (dashboard.tests.test_orchctl_adapter.PostInvocationVerificationTests.test_fingerprint_input_mutation_during_subprocess_retries_under_new_fingerprint) ... ok
test_persistent_input_change_returns_non_cached_structured_transient_failure (dashboard.tests.test_orchctl_adapter.PostInvocationVerificationTests.test_persistent_input_change_returns_non_cached_structured_transient_failure) ... ok
test_post_invocation_input_reverification_failure_is_non_cached_503 (dashboard.tests.test_orchctl_adapter.PostInvocationVerificationTests.test_post_invocation_input_reverification_failure_is_non_cached_503) ... ok
test_state_mutation_during_subprocess_retries_under_new_revision (dashboard.tests.test_orchctl_adapter.PostInvocationVerificationTests.test_state_mutation_during_subprocess_retries_under_new_revision) ... ok
test_all_three_subcommands_use_fixed_argv_and_parse_canonical_fields (dashboard.tests.test_orchctl_adapter.ProcessInvocationTests.test_all_three_subcommands_use_fixed_argv_and_parse_canonical_fields) ... ok
test_excessive_engine_output_is_bounded_and_degraded (dashboard.tests.test_orchctl_adapter.ProcessInvocationTests.test_excessive_engine_output_is_bounded_and_degraded) ... ok
test_fixed_argv_sanitized_env_cwd_shell_false_and_deadline (dashboard.tests.test_orchctl_adapter.ProcessInvocationTests.test_fixed_argv_sanitized_env_cwd_shell_false_and_deadline) ... ok
test_timeout_is_bounded_structured_and_not_cached (dashboard.tests.test_orchctl_adapter.ProcessInvocationTests.test_timeout_is_bounded_structured_and_not_cached) ... ok
test_corrupt_state_engine_failure_is_degraded_and_sanitized (dashboard.tests.test_orchctl_adapter.ScrubbingAndParsingTests.test_corrupt_state_engine_failure_is_degraded_and_sanitized) ... ok
test_raw_stderr_traceback_and_secret_json_error_scrubbed (dashboard.tests.test_orchctl_adapter.ScrubbingAndParsingTests.test_raw_stderr_traceback_and_secret_json_error_scrubbed) ... ok
test_validation_errors_model_consistency_and_next_actions_are_scrubbed (dashboard.tests.test_orchctl_adapter.ScrubbingAndParsingTests.test_validation_errors_model_consistency_and_next_actions_are_scrubbed) ... ok
test_dashboard_config_injectable_seam_and_validation (dashboard.tests.test_paths_store.ConfigTests.test_dashboard_config_injectable_seam_and_validation) ... ok
test_numeric_limits_budgets_timeouts_and_allowlists_exposed (dashboard.tests.test_paths_store.ConfigTests.test_numeric_limits_budgets_timeouts_and_allowlists_exposed) ... ok
test_details_sanitized_and_sensitive_keys_omitted (dashboard.tests.test_paths_store.ErrorEnvelopeTests.test_details_sanitized_and_sensitive_keys_omitted) ... ok
test_error_and_success_envelopes_and_status_mapping (dashboard.tests.test_paths_store.ErrorEnvelopeTests.test_error_and_success_envelopes_and_status_mapping) ... ok
test_sanitize_error_text_scrubs_tracebacks_paths_sessions_and_tokens (dashboard.tests.test_paths_store.ErrorEnvelopeTests.test_sanitize_error_text_scrubs_tracebacks_paths_sessions_and_tokens) ... ok
test_utc_iso_formats_naive_and_aware_timestamps (dashboard.tests.test_paths_store.ErrorEnvelopeTests.test_utc_iso_formats_naive_and_aware_timestamps) ... ok
test_document_allowlist_fixed_quality_tasks_and_rejections (dashboard.tests.test_paths_store.PathValidationTests.test_document_allowlist_fixed_quality_tasks_and_rejections) ... ok
test_lstat_no_follow_metadata_rejects_symlinks_and_secret_paths (dashboard.tests.test_paths_store.PathValidationTests.test_lstat_no_follow_metadata_rejects_symlinks_and_secret_paths) ... ok
test_project_id_canonical_charset_and_max_length (dashboard.tests.test_paths_store.PathValidationTests.test_project_id_canonical_charset_and_max_length) ... ok
test_relative_path_rejects_traversal_encoding_and_malformed_paths (dashboard.tests.test_paths_store.PathValidationTests.test_relative_path_rejects_traversal_encoding_and_malformed_paths) ... ok
test_safe_read_rejects_secret_and_content_paths_before_open (dashboard.tests.test_paths_store.PathValidationTests.test_safe_read_rejects_secret_and_content_paths_before_open) ... ok
test_secret_env_and_token_paths_rejected (dashboard.tests.test_paths_store.PathValidationTests.test_secret_env_and_token_paths_rejected) ... ok
test_symlink_components_and_state_files_rejected (dashboard.tests.test_paths_store.PathValidationTests.test_symlink_components_and_state_files_rejected) ... ok
test_task_and_wave_ids_distinct_from_project_ids (dashboard.tests.test_paths_store.PathValidationTests.test_task_and_wave_ids_distinct_from_project_ids) ... ok
test_corrupt_config_and_missing_project_state_degrade_isolated (dashboard.tests.test_paths_store.StoreTests.test_corrupt_config_and_missing_project_state_degrade_isolated) ... ok
test_index_scale_builds_in_single_pass_shape (dashboard.tests.test_paths_store.StoreTests.test_index_scale_builds_in_single_pass_shape) ... ok
test_list_projects_deterministic_and_isolates_degraded_projects (dashboard.tests.test_paths_store.StoreTests.test_list_projects_deterministic_and_isolates_degraded_projects) ... ok
test_list_projects_empty_and_safe_root_handling (dashboard.tests.test_paths_store.StoreTests.test_list_projects_empty_and_safe_root_handling) ... ok
test_non_regular_or_unusable_lock_is_ignored_without_writes (dashboard.tests.test_paths_store.StoreTests.test_non_regular_or_unusable_lock_is_ignored_without_writes) ... ok
test_project_id_with_dots_and_long_max_id_loads (dashboard.tests.test_paths_store.StoreTests.test_project_id_with_dots_and_long_max_id_loads) ... ok
test_read_only_snapshot_with_preexisting_regular_lock_shares_readonly (dashboard.tests.test_paths_store.StoreTests.test_read_only_snapshot_with_preexisting_regular_lock_shares_readonly) ... ok
test_read_only_snapshot_without_preexisting_lock_creates_nothing (dashboard.tests.test_paths_store.StoreTests.test_read_only_snapshot_without_preexisting_lock_creates_nothing) ... ok
test_revision_stable_and_changes_with_content (dashboard.tests.test_paths_store.StoreTests.test_revision_stable_and_changes_with_content) ... ok
test_single_pass_index_by_task_wave_and_session (dashboard.tests.test_paths_store.StoreTests.test_single_pass_index_by_task_wave_and_session) ... ok
test_symlinked_lock_not_followed_or_modified (dashboard.tests.test_paths_store.StoreTests.test_symlinked_lock_not_followed_or_modified) ... ok
test_gap_makes_collector_not_ok_and_summary_fail (dashboard.tests.test_phase2_accessibility.TestCheckCollectorFailClosed.test_gap_makes_collector_not_ok_and_summary_fail) ... ok
test_main_exits_nonzero_when_only_gap_present (dashboard.tests.test_phase2_accessibility.TestCheckCollectorFailClosed.test_main_exits_nonzero_when_only_gap_present) ... ok
test_main_exits_zero_only_when_no_fail_or_gap (dashboard.tests.test_phase2_accessibility.TestCheckCollectorFailClosed.test_main_exits_zero_only_when_no_fail_or_gap) ... ok
test_00_no_failures_or_gaps (dashboard.tests.test_phase2_accessibility.TestPhase2Accessibility.test_00_no_failures_or_gaps) ... ok
test_01_static_shell_and_assets (dashboard.tests.test_phase2_accessibility.TestPhase2Accessibility.test_01_static_shell_and_assets) ... ok
test_02_css_and_contrast (dashboard.tests.test_phase2_accessibility.TestPhase2Accessibility.test_02_css_and_contrast) ... ok
test_03_freshness_limitations_and_documents (dashboard.tests.test_phase2_accessibility.TestPhase2Accessibility.test_03_freshness_limitations_and_documents) ... ok
test_04_preflight_q001_q002 (dashboard.tests.test_phase2_accessibility.TestPhase2Accessibility.test_04_preflight_q001_q002) ... ok
test_05_node_wrappers_executed (dashboard.tests.test_phase2_accessibility.TestPhase2Accessibility.test_05_node_wrappers_executed) ... ok
test_06_served_shell_browser_checks (dashboard.tests.test_phase2_accessibility.TestPhase2Accessibility.test_06_served_shell_browser_checks) ... ok
test_07_bytecode_cleanup_is_process_scoped_and_mtime_gated (dashboard.tests.test_phase2_accessibility.TestPhase2Accessibility.test_07_bytecode_cleanup_is_process_scoped_and_mtime_gated) ... ok
Phase 2 accessibility checks: PASS (475 passed, 0 failed, 0 gaps, 0 skipped, 475 total)
Selected evidence details:
  [PASS] css.target_min_token: --target-min: 24px
  [PASS] css.focus_visible_outline: 
  [PASS] css.reduced_motion: base + views-a/b/c reduced-motion rules
  [PASS] css.target_size_24px: 
  [PASS] css.reflow_320_and_200_percent: breakpoints, min-width 0, overflow-wrap, internal scroll regions
  [PASS] contrast.tokens_present: 
  [PASS] contrast.text_tokens_aa: min_ratio=5.23; 
  [PASS] contrast.focus_non_text_3to1: color-bg=6.41, color-surface=6.70, color-surface-alt=6.12
  [PASS] views.phase2_structure: 
  [PASS] mutation.no_unsafe_sinks: 
  [PASS] preflight.read_only_probe: read-only probe; no installs/network/writes
  [PASS] preflight.q001_node: node=v24.24.0 major=24
  [PASS] preflight.q002_answered_honestly: browsers=['chromium', 'firefox', 'firefox-esr'] a11y=[] playwright=False
  [PASS] preflight.environment: python=3.13.5 system=Linux 6.12.116+deb13-amd64 node=v24.24.0 browsers={'chromium': 'Chromium 156.0.8078.159 built on Debian GNU/Linux 13 (trixie)', 'firefox': 'Mozilla Firefox 153.9.0esr', 'firefox-esr': 'Mozilla Firefox 153.9.0esr'} a11y_tools=[]
  [PASS] preflight.restricted_harness_available: restricted loopback harness present and static-clean
  [PASS] node.wrappers_executed: exit=0 {'tests': 121, 'pass': 121, 'fail': 0, 'cancelled': 0, 'skipped': 0, 'todo': 0} node=v24.24.0
  [PASS] node.wrappers_pass_count: {"cancelled": 0, "fail": 0, "pass": 121, "skipped": 0, "tests": 121, "todo": 0}
  [PASS] browser.desktop1280.viewport: expected=1280x900@1.0 got={'innerWidth': 1280, 'innerHeight': 900, 'clientWidth': 1265, 'devicePixelRatio': 1, 'userAgent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) HeadlessChrome/156.0.0.0 Safari/537.36'}
  [PASS] browser.desktop1280.shell.target_sizes_24px: checked=21; 
  [PASS] browser.desktop1280.shell.reflow_no_horizontal_scroll: innerWidth=1280 docClient=1265 docScroll=1265 bodyScroll=1265
  [PASS] browser.desktop1280.resources.same_origin: count=18 foreign=
  [PASS] browser.desktop1280.aria_live.polite_attributes: role=status live=polite atomic=true
  [PASS] browser.desktop1280.aria_live.initial_load_suppressed: initial=""
  [PASS] browser.desktop1280.aria_live.refresh_announced: applied=true text="Dashboard updated: activity."
  [PASS] browser.desktop1280.aria_live.no_dropped_announcements: {"channel":"polite","ariaLive":"polite","initialLoad":false,"queue":[],"queueLength":0,"maxQueue":4,"minIntervalMs":1000,"lastAnnounceAt":1798723950730,"suppressedInitial":0,"coalesced":0,"dropped":0,"connectionState":null,"lastAnnouncedConnection":null,"lastText":"Dashboard updated: activity."}
  [PASS] browser.desktop1280.focus_visible.skip_link: active=true focus=true fv=true outline=solid/3px
  [PASS] browser.desktop1280.skip_link.keyboard_reachable_and_visible_on_focus: top=8.0 h=44.0 transform=matrix(1, 0, 0, 1, 0, 8)
  [PASS] browser.desktop1280.skip_link.focuses_main: active=main#main-content.app-main
  [PASS] browser.desktop1280.skip_link.preserves_route: hash=#/projects/fixture-project/overview route=#/projects/fixture-project/overview
  [PASS] browser.desktop1280.skip_link.fragment_hash_ignored: hash=#main-content route=#/projects/fixture-project/overview
  [PASS] browser.desktop1280.skip_link.markdown_fragment_hash_ignored: hash=#section-note route=#/projects/fixture-project/overview
  [PASS] browser.desktop1280.connection.initial_idle_hidden: status=idle hidden=true
  [PASS] browser.desktop1280.connection.connected: status=connected bannerHidden=true banner=""
  [PASS] browser.desktop1280.connection.reconnecting: status=reconnecting bannerHidden=false banner="Live updates are reconnecting. Displayed data may be stale until the connection is restore"
  [PASS] browser.desktop1280.connection.polling: status=polling bannerHidden=false banner="Live stream unavailable; polling for updates automatically."
  [PASS] browser.desktop1280.connection.disconnected: status=disconnected bannerHidden=false banner="Live updates are disconnected. Displayed data may be stale. Reconnect to the local dashboa"
  [PASS] browser.desktop1280.view.overview.aria_current: tabs=1 tab=true project=true breadcrumb=1
  [PASS] browser.desktop1280.view.overview.target_sizes_24px: checked=21; 
  [PASS] browser.desktop1280.view.overview.reflow_no_horizontal_scroll: innerWidth=1280 docClient=1265 docScroll=1265 bodyScroll=1265
  [PASS] browser.desktop1280.view.overview.freshness_surface: 9 rows; 
  [PASS] browser.desktop1280.view.projects.aria_current: tabs=0 projects=0 breadcrumb=1
  [PASS] browser.desktop1280.view.projects.target_sizes_24px: checked=6; 
  [PASS] browser.desktop1280.view.projects.reflow_no_horizontal_scroll: innerWidth=1280 docClient=1265 docScroll=1265 bodyScroll=1265
  [PASS] browser.desktop1280.view.projects.freshness_surface: 6 rows; 
  [PASS] browser.desktop1280.view.health.aria_current: tabs=1 tab=true project=true breadcrumb=1
  [PASS] browser.desktop1280.view.health.target_sizes_24px: checked=15; 
  [PASS] browser.desktop1280.view.health.reflow_no_horizontal_scroll: innerWidth=1280 docClient=1265 docScroll=1265 bodyScroll=1265
  [PASS] browser.desktop1280.view.health.freshness_surface: 9 rows; 
  [PASS] browser.desktop1280.focus_visible.health_button: button="Refetch health" active=true fv=true outline=solid/3px
  [PASS] browser.desktop1280.view.model-lock.aria_current: tabs=1 tab=true project=true breadcrumb=1
  [PASS] browser.desktop1280.view.model-lock.target_sizes_24px: checked=17; 
  [PASS] browser.desktop1280.view.model-lock.reflow_no_horizontal_scroll: innerWidth=1280 docClient=1265 docScroll=1265 bodyScroll=1265
  [PASS] browser.desktop1280.view.agents.aria_current: tabs=1 tab=true project=true breadcrumb=1
  [PASS] browser.desktop1280.view.agents.target_sizes_24px: checked=47; 
  [PASS] browser.desktop1280.view.agents.reflow_no_horizontal_scroll: innerWidth=1280 docClient=1265 docScroll=1265 bodyScroll=1265
  [PASS] browser.desktop1280.view.agents.freshness_surface: 11 rows; 
  [PASS] browser.desktop1280.view.delegations.aria_current: tabs=1 tab=true project=true breadcrumb=1
  [PASS] browser.desktop1280.view.delegations.target_sizes_24px: checked=20; 
  [PASS] browser.desktop1280.view.delegations.reflow_no_horizontal_scroll: innerWidth=1280 docClient=1265 docScroll=1265 bodyScroll=1265
  [PASS] browser.desktop1280.view.activity.aria_current: tabs=1 tab=true project=true breadcrumb=1
  [PASS] browser.desktop1280.view.activity.target_sizes_24px: checked=33; 
  [PASS] browser.desktop1280.view.activity.reflow_no_horizontal_scroll: innerWidth=1280 docClient=1265 docScroll=1265 bodyScroll=1265
  [PASS] browser.desktop1280.view.documents.aria_current: tabs=1 tab=true project=true breadcrumb=1
  [PASS] browser.desktop1280.view.documents.target_sizes_24px: checked=53; 
  [PASS] browser.desktop1280.view.documents.reflow_no_horizontal_scroll: innerWidth=1280 docClient=1265 docScroll=1265 bodyScroll=1265
  [PASS] browser.desktop1280.focus_visible.documents_button: button="ARCHITECTURE — ARCHITECTURE.md" active=true fv=true outline=solid/3px
  [PASS] browser.desktop1280.documents.reader_heading_hierarchy: h4,h4
  [PASS] browser.desktop1280.documents.content_heading_monotonic: h4
  [PASS] browser.desktop1280.documents.content_label_non_heading: p:Document content
  [PASS] browser.desktop1280.documents.content_region_labelled: role=region labelledby=vc-document-content-heading target=h4
  [PASS] browser.desktop1280.documents.reader_derived_limitation: revisionText=true derived=true
  [PASS] browser.desktop1280.documents.reader.target_sizes_24px: checked=54; 
  [PASS] browser.desktop1280.documents.reader.reflow_no_horizontal_scroll: innerWidth=1280 docClient=1265 docScroll=1265 bodyScroll=1265
  [PASS] browser.desktop1280.contrast.contrast_text_aa: samples=81 min=5.23 failures=
  [PASS] browser.desktop1280.contrast.contrast_focus_non_text: focus ratios=6.41,6.70,6.12
  [PASS] browser.desktop1280.keyboard.overview.first_tab_skip_link: {"cls": "skip-link", "id": "", "name": "Skip to main content", "role": "", "tag": "a"}
  [PASS] browser.desktop1280.keyboard.overview.skip_link_enter_focuses_main: before=#/projects/fixture-project/overview after=#/projects/fixture-project/overview active={"cls": "app-main", "id": "main-content", "name": "Project overviewProject: fixture-project? Stage: ExecutingFi", "role": "", "tag": "main"}
  [PASS] browser.desktop1280.keyboard.overview.tab_sequence: tabs=6 distinct=6 sequence=['{"cls": "skip-link", "id": "", "name": "Skip to main content", "role": "", "tag": "a"}', '{"cls": "project-link.is-current", "id": "", "name": "fixture-projectFixture project fixture-project for dashboard", "role": "", "tag": "a"}', '{"cls": "breadcrumb-link.back-to-projects", "id": "", "name": "Projects", "role": "back-to-projects", "tag": "a"}', '{"cls": "breadcrumb-link", "id": "", "name": "Project fixture-project", "role": "", "tag": "a"}', '{"cls": "tab-link.is-current", "id": "", "name": "Overview", "role": "", "tag": "a"}', '{"cls": "tab-link", "id": "", "name": "Health", "role": "", "tag": "a"}']
  [PASS] browser.desktop1280.keyboard.overview.shift_tab_reverses: expected={"cls": "tab-link.is-current", "id": "", "name": "Overview", "role": "", "tag": "a"} got={"cls": "tab-link.is-current", "id": "", "name": "Overview", "role": "", "tag": "a"}
  [PASS] browser.desktop1280.keyboard.overview.no_keyboard_trap: unique_focus_states=22 max_repeat=0
  [PASS] browser.desktop1280.keyboard.projects.first_tab_skip_link: {"cls": "skip-link", "id": "", "name": "Skip to main content", "role": "", "tag": "a"}
  [PASS] browser.desktop1280.keyboard.projects.tab_sequence: tabs=6 distinct=6 sequence=['{"cls": "skip-link", "id": "", "name": "Skip to main content", "role": "", "tag": "a"}', '{"cls": "project-link", "id": "", "name": "fixture-projectFixture project fixture-project for dashboard", "role": "", "tag": "a"}', '{"cls": "view-link", "id": "", "name": "fixture-project \\u2014 Fixture project fixture-project for dashbo", "role": "", "tag": "a"}', '{"cls": "project-card-link", "id": "", "name": "Fixture project fixture-project for dashboard read-only test", "role": "", "tag": "a"}', '{"cls": "view-link", "id": "", "name": "Open project overview", "role": "", "tag": "a"}', '{"cls": "view-link", "id": "", "name": "View full health (orchctl validation)", "role": "", "tag": "a"}']
  [PASS] browser.desktop1280.keyboard.projects.shift_tab_reverses: expected={"cls": "view-link", "id": "", "name": "Open project overview", "role": "", "tag": "a"} got={"cls": "view-link", "id": "", "name": "Open project overview", "role": "", "tag": "a"}
  [PASS] browser.desktop1280.keyboard.projects.no_keyboard_trap: unique_focus_states=7 max_repeat=0
  [PASS] browser.desktop1280.keyboard.health.first_tab_skip_link: {"cls": "skip-link", "id": "", "name": "Skip to main content", "role": "", "tag": "a"}
  [PASS] browser.desktop1280.keyboard.health.tab_sequence: tabs=6 distinct=6 sequence=['{"cls": "skip-link", "id": "", "name": "Skip to main content", "role": "", "tag": "a"}', '{"cls": "project-link.is-current", "id": "", "name": "fixture-projectFixture project fixture-project for dashboard", "role": "", "tag": "a"}', '{"cls": "breadcrumb-link.back-to-projects", "id": "", "name": "Projects", "role": "back-to-projects", "tag": "a"}', '{"cls": "breadcrumb-link", "id": "", "name": "Project fixture-project", "role": "", "tag": "a"}', '{"cls": "tab-link", "id": "", "name": "Overview", "role": "", "tag": "a"}', '{"cls": "tab-link.is-current", "id": "", "name": "Health", "role": "", "tag": "a"}']
  [PASS] browser.desktop1280.keyboard.health.shift_tab_reverses: expected={"cls": "tab-link", "id": "", "name": "Overview", "role": "", "tag": "a"} got={"cls": "tab-link", "id": "", "name": "Overview", "role": "", "tag": "a"}
  [PASS] browser.desktop1280.keyboard.health.no_keyboard_trap: unique_focus_states=15 max_repeat=0
  [PASS] browser.desktop1280.keyboard.model-lock.first_tab_skip_link: {"cls": "skip-link", "id": "", "name": "Skip to main content", "role": "", "tag": "a"}
  [PASS] browser.desktop1280.keyboard.model-lock.tab_sequence: tabs=6 distinct=6 sequence=['{"cls": "skip-link", "id": "", "name": "Skip to main content", "role": "", "tag": "a"}', '{"cls": "project-link.is-current", "id": "", "name": "fixture-projectFixture project fixture-project for dashboard", "role": "", "tag": "a"}', '{"cls": "breadcrumb-link.back-to-projects", "id": "", "name": "Projects", "role": "back-to-projects", "tag": "a"}', '{"cls": "breadcrumb-link", "id": "", "name": "Project fixture-project", "role": "", "tag": "a"}', '{"cls": "tab-link", "id": "", "name": "Overview", "role": "", "tag": "a"}', '{"cls": "tab-link", "id": "", "name": "Health", "role": "", "tag": "a"}']
  [PASS] browser.desktop1280.keyboard.model-lock.shift_tab_reverses: expected={"cls": "tab-link", "id": "", "name": "Overview", "role": "", "tag": "a"} got={"cls": "tab-link", "id": "", "name": "Overview", "role": "", "tag": "a"}
  [PASS] browser.desktop1280.keyboard.model-lock.no_keyboard_trap: unique_focus_states=18 max_repeat=0
  [PASS] browser.desktop1280.keyboard.agents.first_tab_skip_link: {"cls": "skip-link", "id": "", "name": "Skip to main content", "role": "", "tag": "a"}
  [PASS] browser.desktop1280.keyboard.agents.tab_sequence: tabs=6 distinct=6 sequence=['{"cls": "skip-link", "id": "", "name": "Skip to main content", "role": "", "tag": "a"}', '{"cls": "project-link.is-current", "id": "", "name": "fixture-projectFixture project fixture-project for dashboard", "role": "", "tag": "a"}', '{"cls": "breadcrumb-link.back-to-projects", "id": "", "name": "Projects", "role": "back-to-projects", "tag": "a"}', '{"cls": "breadcrumb-link", "id": "", "name": "Project fixture-project", "role": "", "tag": "a"}', '{"cls": "tab-link", "id": "", "name": "Overview", "role": "", "tag": "a"}', '{"cls": "tab-link", "id": "", "name": "Health", "role": "", "tag": "a"}']
  [PASS] browser.desktop1280.keyboard.agents.shift_tab_reverses: expected={"cls": "tab-link", "id": "", "name": "Overview", "role": "", "tag": "a"} got={"cls": "tab-link", "id": "", "name": "Overview", "role": "", "tag": "a"}
  [PASS] browser.desktop1280.keyboard.agents.no_keyboard_trap: unique_focus_states=24 max_repeat=0
  [PASS] browser.desktop1280.keyboard.delegations.first_tab_skip_link: {"cls": "skip-link", "id": "", "name": "Skip to main content", "role": "", "tag": "a"}
  [PASS] browser.desktop1280.keyboard.delegations.tab_sequence: tabs=6 distinct=6 sequence=['{"cls": "skip-link", "id": "", "name": "Skip to main content", "role": "", "tag": "a"}', '{"cls": "project-link.is-current", "id": "", "name": "fixture-projectFixture project fixture-project for dashboard", "role": "", "tag": "a"}', '{"cls": "breadcrumb-link.back-to-projects", "id": "", "name": "Projects", "role": "back-to-projects", "tag": "a"}', '{"cls": "breadcrumb-link", "id": "", "name": "Project fixture-project", "role": "", "tag": "a"}', '{"cls": "tab-link", "id": "", "name": "Overview", "role": "", "tag": "a"}', '{"cls": "tab-link", "id": "", "name": "Health", "role": "", "tag": "a"}']
  [PASS] browser.desktop1280.keyboard.delegations.shift_tab_reverses: expected={"cls": "tab-link", "id": "", "name": "Overview", "role": "", "tag": "a"} got={"cls": "tab-link", "id": "", "name": "Overview", "role": "", "tag": "a"}
  [PASS] browser.desktop1280.keyboard.delegations.no_keyboard_trap: unique_focus_states=21 max_repeat=0
  [PASS] browser.desktop1280.keyboard.activity.first_tab_skip_link: {"cls": "skip-link", "id": "", "name": "Skip to main content", "role": "", "tag": "a"}
  [PASS] browser.desktop1280.keyboard.activity.tab_sequence: tabs=6 distinct=6 sequence=['{"cls": "skip-link", "id": "", "name": "Skip to main content", "role": "", "tag": "a"}', '{"cls": "project-link.is-current", "id": "", "name": "fixture-projectFixture project fixture-project for dashboard", "role": "", "tag": "a"}', '{"cls": "breadcrumb-link.back-to-projects", "id": "", "name": "Projects", "role": "back-to-projects", "tag": "a"}', '{"cls": "breadcrumb-link", "id": "", "name": "Project fixture-project", "role": "", "tag": "a"}', '{"cls": "tab-link", "id": "", "name": "Overview", "role": "", "tag": "a"}', '{"cls": "tab-link", "id": "", "name": "Health", "role": "", "tag": "a"}']
  [PASS] browser.desktop1280.keyboard.activity.shift_tab_reverses: expected={"cls": "tab-link", "id": "", "name": "Overview", "role": "", "tag": "a"} got={"cls": "tab-link", "id": "", "name": "Overview", "role": "", "tag": "a"}
  [PASS] browser.desktop1280.keyboard.activity.no_keyboard_trap: unique_focus_states=24 max_repeat=0
  [PASS] browser.desktop1280.keyboard.documents.first_tab_skip_link: {"cls": "skip-link", "id": "", "name": "Skip to main content", "role": "", "tag": "a"}
  [PASS] browser.desktop1280.keyboard.documents.tab_sequence: tabs=6 distinct=6 sequence=['{"cls": "skip-link", "id": "", "name": "Skip to main content", "role": "", "tag": "a"}', '{"cls": "project-link.is-current", "id": "", "name": "fixture-projectFixture project fixture-project for dashboard", "role": "", "tag": "a"}', '{"cls": "breadcrumb-link.back-to-projects", "id": "", "name": "Projects", "role": "back-to-projects", "tag": "a"}', '{"cls": "breadcrumb-link", "id": "", "name": "Project fixture-project", "role": "", "tag": "a"}', '{"cls": "tab-link", "id": "", "name": "Overview", "role": "", "tag": "a"}', '{"cls": "tab-link", "id": "", "name": "Health", "role": "", "tag": "a"}']
  [PASS] browser.desktop1280.keyboard.documents.shift_tab_reverses: expected={"cls": "tab-link", "id": "", "name": "Overview", "role": "", "tag": "a"} got={"cls": "tab-link", "id": "", "name": "Overview", "role": "", "tag": "a"}
  [PASS] browser.desktop1280.keyboard.documents.no_keyboard_trap: unique_focus_states=24 max_repeat=0
  [PASS] browser.zoom200_640.viewport: expected=640x450@2.0 got={'innerWidth': 640, 'innerHeight': 450, 'clientWidth': 625, 'devicePixelRatio': 2, 'userAgent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) HeadlessChrome/156.0.0.0 Safari/537.36'}
  [PASS] browser.zoom200_640.shell.target_sizes_24px: checked=21; 
  [PASS] browser.zoom200_640.shell.reflow_no_horizontal_scroll: innerWidth=640 docClient=625 docScroll=625 bodyScroll=625
  [PASS] browser.zoom200_640.resources.same_origin: count=18 foreign=
  [PASS] browser.zoom200_640.aria_live.polite_attributes: role=status live=polite atomic=true
  [PASS] browser.zoom200_640.aria_live.initial_load_suppressed: initial=""
  [PASS] browser.zoom200_640.aria_live.refresh_announced: applied=true text="Dashboard updated: activity."
  [PASS] browser.zoom200_640.aria_live.no_dropped_announcements: {"channel":"polite","ariaLive":"polite","initialLoad":false,"queue":[],"queueLength":0,"maxQueue":4,"minIntervalMs":1000,"lastAnnounceAt":1798723965147,"suppressedInitial":0,"coalesced":0,"dropped":0,"connectionState":null,"lastAnnouncedConnection":null,"lastText":"Dashboard updated: activity."}
  [PASS] browser.zoom200_640.focus_visible.skip_link: active=true focus=true fv=true outline=solid/3px
  [PASS] browser.zoom200_640.skip_link.keyboard_reachable_and_visible_on_focus: top=8.0 h=44.0 transform=matrix(1, 0, 0, 1, 0, 8)
  [PASS] browser.zoom200_640.skip_link.focuses_main: active=main#main-content.app-main
  [PASS] browser.zoom200_640.skip_link.preserves_route: hash=#/projects/fixture-project/overview route=#/projects/fixture-project/overview
  [PASS] browser.zoom200_640.skip_link.fragment_hash_ignored: hash=#main-content route=#/projects/fixture-project/overview
  [PASS] browser.zoom200_640.skip_link.markdown_fragment_hash_ignored: hash=#section-note route=#/projects/fixture-project/overview
  [PASS] browser.zoom200_640.connection.initial_idle_hidden: status=idle hidden=true
  [PASS] browser.zoom200_640.connection.connected: status=connected bannerHidden=true banner=""
  [PASS] browser.zoom200_640.connection.reconnecting: status=reconnecting bannerHidden=false banner="Live updates are reconnecting. Displayed data may be stale until the connection is restore"
  [PASS] browser.zoom200_640.connection.polling: status=polling bannerHidden=false banner="Live stream unavailable; polling for updates automatically."
  [PASS] browser.zoom200_640.connection.disconnected: status=disconnected bannerHidden=false banner="Live updates are disconnected. Displayed data may be stale. Reconnect to the local dashboa"
  [PASS] browser.zoom200_640.view.overview.aria_current: tabs=1 tab=true project=true breadcrumb=1
  [PASS] browser.zoom200_640.view.overview.target_sizes_24px: checked=21; 
  [PASS] browser.zoom200_640.view.overview.reflow_no_horizontal_scroll: innerWidth=640 docClient=625 docScroll=625 bodyScroll=625
  [PASS] browser.zoom200_640.view.overview.freshness_surface: 9 rows; 
  [PASS] browser.zoom200_640.view.projects.aria_current: tabs=0 projects=0 breadcrumb=1
  [PASS] browser.zoom200_640.view.projects.target_sizes_24px: checked=6; 
  [PASS] browser.zoom200_640.view.projects.reflow_no_horizontal_scroll: innerWidth=640 docClient=625 docScroll=625 bodyScroll=625
  [PASS] browser.zoom200_640.view.projects.freshness_surface: 6 rows; 
  [PASS] browser.zoom200_640.view.health.aria_current: tabs=1 tab=true project=true breadcrumb=1
  [PASS] browser.zoom200_640.view.health.target_sizes_24px: checked=15; 
  [PASS] browser.zoom200_640.view.health.reflow_no_horizontal_scroll: innerWidth=640 docClient=625 docScroll=625 bodyScroll=625
  [PASS] browser.zoom200_640.view.health.freshness_surface: 9 rows; 
  [PASS] browser.zoom200_640.focus_visible.health_button: button="Refetch health" active=true fv=true outline=solid/3px
  [PASS] browser.zoom200_640.view.model-lock.aria_current: tabs=1 tab=true project=true breadcrumb=1
  [PASS] browser.zoom200_640.view.model-lock.target_sizes_24px: checked=17; 
  [PASS] browser.zoom200_640.view.model-lock.reflow_no_horizontal_scroll: innerWidth=640 docClient=625 docScroll=625 bodyScroll=625
  [PASS] browser.zoom200_640.view.agents.aria_current: tabs=1 tab=true project=true breadcrumb=1
  [PASS] browser.zoom200_640.view.agents.target_sizes_24px: checked=47; 
  [PASS] browser.zoom200_640.view.agents.reflow_no_horizontal_scroll: innerWidth=640 docClient=625 docScroll=625 bodyScroll=625
  [PASS] browser.zoom200_640.view.agents.freshness_surface: 11 rows; 
  [PASS] browser.zoom200_640.view.delegations.aria_current: tabs=1 tab=true project=true breadcrumb=1
  [PASS] browser.zoom200_640.view.delegations.target_sizes_24px: checked=20; 
  [PASS] browser.zoom200_640.view.delegations.reflow_no_horizontal_scroll: innerWidth=640 docClient=625 docScroll=625 bodyScroll=625
  [PASS] browser.zoom200_640.view.activity.aria_current: tabs=1 tab=true project=true breadcrumb=1
  [PASS] browser.zoom200_640.view.activity.target_sizes_24px: checked=33; 
  [PASS] browser.zoom200_640.view.activity.reflow_no_horizontal_scroll: innerWidth=640 docClient=625 docScroll=625 bodyScroll=625
  [PASS] browser.zoom200_640.view.documents.aria_current: tabs=1 tab=true project=true breadcrumb=1
  [PASS] browser.zoom200_640.view.documents.target_sizes_24px: checked=53; 
  [PASS] browser.zoom200_640.view.documents.reflow_no_horizontal_scroll: innerWidth=640 docClient=625 docScroll=625 bodyScroll=625
  [PASS] browser.zoom200_640.focus_visible.documents_button: button="ARCHITECTURE — ARCHITECTURE.md" active=true fv=true outline=solid/3px
  [PASS] browser.zoom200_640.documents.reader_heading_hierarchy: h4,h4
  [PASS] browser.zoom200_640.documents.content_heading_monotonic: h4
  [PASS] browser.zoom200_640.documents.content_label_non_heading: p:Document content
  [PASS] browser.zoom200_640.documents.content_region_labelled: role=region labelledby=vc-document-content-heading target=h4
  [PASS] browser.zoom200_640.documents.reader_derived_limitation: revisionText=true derived=true
  [PASS] browser.zoom200_640.documents.reader.target_sizes_24px: checked=54; 
  [PASS] browser.zoom200_640.documents.reader.reflow_no_horizontal_scroll: innerWidth=640 docClient=625 docScroll=625 bodyScroll=625
  [PASS] browser.zoom200_640.contrast.contrast_text_aa: samples=81 min=5.23 failures=
  [PASS] browser.zoom200_640.contrast.contrast_focus_non_text: focus ratios=6.41,6.70,6.12
  [PASS] browser.reflow320.viewport: expected=320x800@1.0 got={'innerWidth': 320, 'innerHeight': 800, 'clientWidth': 305, 'devicePixelRatio': 1, 'userAgent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) HeadlessChrome/156.0.0.0 Safari/537.36'}
  [PASS] browser.reflow320.shell.target_sizes_24px: checked=21; 
  [PASS] browser.reflow320.shell.reflow_no_horizontal_scroll: innerWidth=320 docClient=305 docScroll=305 bodyScroll=305
  [PASS] browser.reflow320.resources.same_origin: count=18 foreign=
  [PASS] browser.reflow320.aria_live.polite_attributes: role=status live=polite atomic=truetest_concurrent_api_and_sse_observe_only_complete_atomic_snapshots (dashboard.tests.test_phase2_concurrency.AtomicSnapshotConcurrencyTests.test_concurrent_api_and_sse_observe_only_complete_atomic_snapshots) ... ok
test_fingerprint_tree_refuses_repository_root_and_allows_temp_root (dashboard.tests.test_phase2_concurrency.RealRepositoryIsolationTests.test_fingerprint_tree_refuses_repository_root_and_allows_temp_root) ... ok
test_stable_snapshot_allowlist_rejects_forbidden_paths_before_reads (dashboard.tests.test_phase2_concurrency.RealRepositoryIsolationTests.test_stable_snapshot_allowlist_rejects_forbidden_paths_before_reads) ... ok
test_stable_snapshot_never_reads_secret_or_mutable_roots (dashboard.tests.test_phase2_concurrency.RealRepositoryIsolationTests.test_stable_snapshot_never_reads_secret_or_mutable_roots) ... ok
test_temp_state_changes_sse_and_reads_leave_real_repository_write_free (dashboard.tests.test_phase2_concurrency.RealRepositoryIsolationTests.test_temp_state_changes_sse_and_reads_leave_real_repository_write_free)
Temp mutations/reads/SSE trigger zero in-process repository writes. ... ok
test_write_guard_blocks_repository_writes_before_creating_or_modifying_files (dashboard.tests.test_phase2_concurrency.RealRepositoryIsolationTests.test_write_guard_blocks_repository_writes_before_creating_or_modifying_files) ... ok
test_install_signal_handlers_sigint_sigterm_and_non_main_thread (dashboard.tests.test_phase2_concurrency.SignalShutdownTests.test_install_signal_handlers_sigint_sigterm_and_non_main_thread) ... ok
test_run_server_clean_shutdown_on_sigint_and_sigterm (dashboard.tests.test_phase2_concurrency.SignalShutdownTests.test_run_server_clean_shutdown_on_sigint_and_sigterm) ... ok
test_shutdown_releases_sse_pollers_workers_and_listening_socket (dashboard.tests.test_phase2_concurrency.WorkerAndShutdownTests.test_shutdown_releases_sse_pollers_workers_and_listening_socket) ... ok
test_worker_cap_saturation_releases_workers_and_connection_cap (dashboard.tests.test_phase2_concurrency.WorkerAndShutdownTests.test_worker_cap_saturation_releases_workers_and_connection_cap) ... ok
test_activity_and_document_query_parameter_validation (dashboard.tests.test_phase2_contract.Phase2ContractHttpTests.test_activity_and_document_query_parameter_validation) ... ok
test_activity_pagination_limits_order_and_no_duplicates_or_gaps (dashboard.tests.test_phase2_contract.Phase2ContractHttpTests.test_activity_pagination_limits_order_and_no_duplicates_or_gaps) ... ok
test_corrupt_state_project_returns_structured_503 (dashboard.tests.test_phase2_contract.Phase2ContractHttpTests.test_corrupt_state_project_returns_structured_503) ... ok
test_documents_list_get_allowlist_multi_segment_and_size_cap_isolated (dashboard.tests.test_phase2_contract.Phase2ContractHttpTests.test_documents_list_get_allowlist_multi_segment_and_size_cap_isolated) ... ok
test_every_documented_route_parameter_validation (dashboard.tests.test_phase2_contract.Phase2ContractHttpTests.test_every_documented_route_parameter_validation) ... ok
test_every_phase2_json_route_get_head_envelope_cache_etag_and_304 (dashboard.tests.test_phase2_contract.Phase2ContractHttpTests.test_every_phase2_json_route_get_head_envelope_cache_etag_and_304) ... ok
test_head_events_no_subscription_and_sse_stream_headers (dashboard.tests.test_phase2_contract.Phase2ContractHttpTests.test_head_events_no_subscription_and_sse_stream_headers) ... ok
test_host_and_origin_validation_403 (dashboard.tests.test_phase2_contract.Phase2ContractHttpTests.test_host_and_origin_validation_403) ... ok
test_http_bounds_content_type_and_malformed_request_handling (dashboard.tests.test_phase2_contract.Phase2ContractHttpTests.test_http_bounds_content_type_and_malformed_request_handling) ... ok
test_injected_500_internal_error_is_sanitized (dashboard.tests.test_phase2_contract.Phase2ContractHttpTests.test_injected_500_internal_error_is_sanitized) ... ok
test_lock_absent_health_returns_503_lock_unavailable_without_creation (dashboard.tests.test_phase2_contract.Phase2ContractHttpTests.test_lock_absent_health_returns_503_lock_unavailable_without_creation) ... ok
test_methods_405_allow_no_cors_and_no_state_change (dashboard.tests.test_phase2_contract.Phase2ContractHttpTests.test_methods_405_allow_no_cors_and_no_state_change) ... ok
test_missing_catalog_agents_returns_503_degraded_isolated (dashboard.tests.test_phase2_contract.Phase2ContractHttpTests.test_missing_catalog_agents_returns_503_degraded_isolated) ... ok
test_revision_stability_change_and_etag_never_stale (dashboard.tests.test_phase2_contract.Phase2ContractHttpTests.test_revision_stability_change_and_etag_never_stale) ... ok
test_static_routes_cache_mime_etag_304_head_and_never_stale (dashboard.tests.test_phase2_contract.Phase2ContractHttpTests.test_static_routes_cache_mime_etag_304_head_and_never_stale) ... ok
test_unknown_routes_404_and_unknown_project_404_and_invalid_ids_400 (dashboard.tests.test_phase2_contract.Phase2ContractHttpTests.test_unknown_routes_404_and_unknown_project_404_and_invalid_ids_400) ... ok
test_documented_phase2_contract_matches_runtime_registry_subset (dashboard.tests.test_phase2_contract.Phase2ContractRegistryTests.test_documented_phase2_contract_matches_runtime_registry_subset) ... ok
test_parameter_cell_parser_rejects_drift_and_unknown_forms (dashboard.tests.test_phase2_contract.Phase2ContractRegistryTests.test_parameter_cell_parser_rejects_drift_and_unknown_forms) ... ok
test_phase2_subset_stays_green_when_phase3_routes_register (dashboard.tests.test_phase2_contract.Phase2ContractRegistryTests.test_phase2_subset_stays_green_when_phase3_routes_register) ... ok
test_registry_rejects_extra_phase2_route_and_non_get_head_method (dashboard.tests.test_phase2_contract.Phase2ContractRegistryTests.test_registry_rejects_extra_phase2_route_and_non_get_head_method) ... ok
test_default_report_leaves_repository_and_temp_root_unchanged (dashboard.tests.test_phase2_performance.DefaultModeBenchmarkTests.test_default_report_leaves_repository_and_temp_root_unchanged) ... ok
test_default_report_mode_samples_and_metric_completeness (dashboard.tests.test_phase2_performance.DefaultModeBenchmarkTests.test_default_report_mode_samples_and_metric_completeness) ... ok
test_evidence_report_lists_required_metrics_and_interval (dashboard.tests.test_phase2_performance.DefaultModeBenchmarkTests.test_evidence_report_lists_required_metrics_and_interval) ... ok
test_benchmark_cli_emits_complete_schema_and_fixture_summary (dashboard.tests.test_phase2_performance.Phase2PerformanceBenchmarkTests.test_benchmark_cli_emits_complete_schema_and_fixture_summary) ... ok
test_benchmark_leaves_repository_file_hashes_unchanged (dashboard.tests.test_phase2_performance.Phase2PerformanceBenchmarkTests.test_benchmark_leaves_repository_file_hashes_unchanged) ... ok
test_default_mode_sample_plan_uses_at_least_20_samples (dashboard.tests.test_phase2_performance.Phase2PerformanceBenchmarkTests.test_default_mode_sample_plan_uses_at_least_20_samples) ... ok
test_metric_schema_and_threshold_evaluation_fields (dashboard.tests.test_phase2_performance.Phase2PerformanceBenchmarkTests.test_metric_schema_and_threshold_evaluation_fields) ... ok
test_payload_ceilings_and_lightweight_health_no_state_reads (dashboard.tests.test_phase2_performance.Phase2PerformanceBenchmarkTests.test_payload_ceilings_and_lightweight_health_no_state_reads) ... ok
test_snapshot_never_reads_secret_or_mutable_roots (dashboard.tests.test_phase2_performance.Phase2PerformanceBenchmarkTests.test_snapshot_never_reads_secret_or_mutable_roots) ... ok
test_static_etag_sse_and_frontend_metrics_contract (dashboard.tests.test_phase2_performance.Phase2PerformanceBenchmarkTests.test_static_etag_sse_and_frontend_metrics_contract) ... ok
test_absent_and_0444_lock_health_degraded_zero_spawn_no_writes (dashboard.tests.test_phase2_readonly.LockReadOnlyTests.test_absent_and_0444_lock_health_degraded_zero_spawn_no_writes) ... ok
test_preexisting_lock_readonly_snapshot_all_routes_and_health_ok (dashboard.tests.test_phase2_readonly.LockReadOnlyTests.test_preexisting_lock_readonly_snapshot_all_routes_and_health_ok) ... ok
test_readonly_snapshot_all_read_routes_with_absent_and_0444_lock (dashboard.tests.test_phase2_readonly.LockReadOnlyTests.test_readonly_snapshot_all_read_routes_with_absent_and_0444_lock) ... ok
test_cross_project_symlink_and_traversal_rejection (dashboard.tests.test_phase2_readonly.ReadOnlyBoundaryTests.test_cross_project_symlink_and_traversal_rejection) ... ok
test_fingerprint_tree_refuses_repository_root_and_allows_temp_root (dashboard.tests.test_phase2_readonly.ReadOnlyBoundaryTests.test_fingerprint_tree_refuses_repository_root_and_allows_temp_root) ... ok
test_repository_write_guard_blocks_before_creating_or_modifying_files (dashboard.tests.test_phase2_readonly.ReadOnlyBoundaryTests.test_repository_write_guard_blocks_before_creating_or_modifying_files) ... ok
test_route_allowlist_mutating_methods_404_controls_and_no_writes (dashboard.tests.test_phase2_readonly.ReadOnlyBoundaryTests.test_route_allowlist_mutating_methods_404_controls_and_no_writes) ... ok
test_connection_worker_cap_returns_structured_503_and_recovers (dashboard.tests.test_phase2_readonly.SlowClientAndCapTests.test_connection_worker_cap_returns_structured_503_and_recovers) ... ok
test_host_origin_csp_and_security_headers_on_read_routes (dashboard.tests.test_phase2_readonly.SlowClientAndCapTests.test_host_origin_csp_and_security_headers_on_read_routes) ... ok
test_slow_header_body_idle_and_nonreading_sse_timeout_evict_threads_return (dashboard.tests.test_phase2_readonly.SlowClientAndCapTests.test_slow_header_body_idle_and_nonreading_sse_timeout_evict_threads_return) ... ok
test_instrumented_server_never_opens_reads_or_stats_token_secret_or_opencode_contents (dashboard.tests.test_phase2_security.AuditTests.test_instrumented_server_never_opens_reads_or_stats_token_secret_or_opencode_contents) ... ok
test_paths_helpers_reject_secret_token_and_opencode_content_before_io (dashboard.tests.test_phase2_security.AuditTests.test_paths_helpers_reject_secret_token_and_opencode_content_before_io) ... ok
test_static_ast_audit_no_token_secret_io_stat_or_opencode_content_read (dashboard.tests.test_phase2_security.AuditTests.test_static_ast_audit_no_token_secret_io_stat_or_opencode_content_read) ... ok
test_symlinked_fingerprint_inputs_rejected_before_spawn (dashboard.tests.test_phase2_security.AuditTests.test_symlinked_fingerprint_inputs_rejected_before_spawn) ... ok
test_canary_readable_token_no_leak_across_all_surfaces_and_logs (dashboard.tests.test_phase2_security.CanaryLeakTests.test_canary_readable_token_no_leak_across_all_surfaces_and_logs) ... ok
test_canary_session_and_control_sequences_in_path_query_never_logged (dashboard.tests.test_phase2_security.CanaryLeakTests.test_canary_session_and_control_sequences_in_path_query_never_logged) ... ok
test_symlinked_projects_state_documents_static_and_events_rejected (dashboard.tests.test_phase2_security.FilesystemBoundaryTests.test_symlinked_projects_state_documents_static_and_events_rejected) ... ok
test_traversal_encoded_nul_backslash_duplicate_slash_and_cross_project (dashboard.tests.test_phase2_security.FilesystemBoundaryTests.test_traversal_encoded_nul_backslash_duplicate_slash_and_cross_project) ... ok
test_corrupt_state_engine_failure_stderr_path_traceback_sanitized (dashboard.tests.test_phase2_security.HttpResponseSecurityTests.test_corrupt_state_engine_failure_stderr_path_traceback_sanitized) ... ok
test_injected_handler_exception_sanitized_500_envelope_and_logs (dashboard.tests.test_phase2_security.HttpResponseSecurityTests.test_injected_handler_exception_sanitized_500_envelope_and_logs) ... ok
test_unreadable_state_config_catalog_document_degraded_other_projects_work (dashboard.tests.test_phase2_security.HttpResponseSecurityTests.test_unreadable_state_config_catalog_document_degraded_other_projects_work) ... ok
test_csp_security_headers_all_response_types_and_static_shell_audit (dashboard.tests.test_phase2_security.TransportSecurityTests.test_csp_security_headers_all_response_types_and_static_shell_audit) ... ok
test_host_and_origin_validation_edge_cases (dashboard.tests.test_phase2_security.TransportSecurityTests.test_host_and_origin_validation_edge_cases) ... ok
test_mutating_methods_405_before_route_handling_no_state_change (dashboard.tests.test_phase2_security.TransportSecurityTests.test_mutating_methods_405_before_route_handling_no_state_change) ... ok
test_direct_atomic_replace_emits_one_event_and_suppresses_duplicate (dashboard.tests.test_phase2_sse.DirectAtomicReplacementTests.test_direct_atomic_replace_emits_one_event_and_suppresses_duplicate) ... ok
test_connection_cap_32_structured_503_and_cleanup (dashboard.tests.test_phase2_sse.RealOrchctlSseTests.test_connection_cap_32_structured_503_and_cleanup) ... ok
test_idle_stream_heartbeat_comment_and_cleanup (dashboard.tests.test_phase2_sse.RealOrchctlSseTests.test_idle_stream_heartbeat_comment_and_cleanup) ... ok
test_per_project_isolation_and_independent_sequences (dashboard.tests.test_phase2_sse.RealOrchctlSseTests.test_per_project_isolation_and_independent_sequences) ... ok
test_real_orchctl_mutation_emits_state_changed_within_budget_no_duplicates (dashboard.tests.test_phase2_sse.RealOrchctlSseTests.test_real_orchctl_mutation_emits_state_changed_within_budget_no_duplicates) ... ok
test_reconnect_last_event_id_same_instance_skip_no_replay (dashboard.tests.test_phase2_sse.RealOrchctlSseTests.test_reconnect_last_event_id_same_instance_skip_no_replay) ... ok
test_restart_epoch_reset_connected_and_refetch_semantics (dashboard.tests.test_phase2_sse.RealOrchctlSseTests.test_restart_epoch_reset_connected_and_refetch_semantics) ... ok
test_adapter_lock_timeout_and_degraded_failures_are_sanitized_503 (dashboard.tests.test_projects_api.ProjectDetailTests.test_adapter_lock_timeout_and_degraded_failures_are_sanitized_503) ... ok
test_corrupt_unreadable_and_missing_state_errors_are_structured (dashboard.tests.test_projects_api.ProjectDetailTests.test_corrupt_unreadable_and_missing_state_errors_are_structured) ... ok
test_detail_healthy_exact_fields_rollups_and_adapter_parity (dashboard.tests.test_projects_api.ProjectDetailTests.test_detail_healthy_exact_fields_rollups_and_adapter_parity) ... ok
test_detail_migrated_lock_reports_migration_count (dashboard.tests.test_projects_api.ProjectDetailTests.test_detail_migrated_lock_reports_migration_count) ... ok
test_detail_model_lock_summary_and_next_actions_parity_with_copied_orchctl (dashboard.tests.test_projects_api.ProjectDetailTests.test_detail_model_lock_summary_and_next_actions_parity_with_copied_orchctl) ... ok
test_detail_persistent_input_fingerprint_mismatch_returns_structured_transient_503 (dashboard.tests.test_projects_api.ProjectDetailTests.test_detail_persistent_input_fingerprint_mismatch_returns_structured_transient_503) ... ok
test_detail_persistent_revision_mismatch_returns_structured_transient_503 (dashboard.tests.test_projects_api.ProjectDetailTests.test_detail_persistent_revision_mismatch_returns_structured_transient_503) ... ok
test_detail_reloads_snapshot_when_state_changes_between_load_and_adapter (dashboard.tests.test_projects_api.ProjectDetailTests.test_detail_reloads_snapshot_when_state_changes_between_load_and_adapter) ... ok
test_detail_retries_when_input_fingerprint_changes_between_snapshot_and_adapter (dashboard.tests.test_projects_api.ProjectDetailTests.test_detail_retries_when_input_fingerprint_changes_between_snapshot_and_adapter) ... ok
test_detail_sorted_projections_capped_failures_gates_and_redaction_canaries (dashboard.tests.test_projects_api.ProjectDetailTests.test_detail_sorted_projections_capped_failures_gates_and_redaction_canaries) ... ok
test_no_writes_and_no_direct_secret_or_file_access_in_modules (dashboard.tests.test_projects_api.ProjectDetailTests.test_no_writes_and_no_direct_secret_or_file_access_in_modules) ... ok
test_unknown_path_like_and_symlinked_ids_return_404_without_paths (dashboard.tests.test_projects_api.ProjectDetailTests.test_unknown_path_like_and_symlinked_ids_return_404_without_paths) ... ok
test_degraded_entries_are_isolated_and_symlink_project_dirs_skipped (dashboard.tests.test_projects_api.ProjectsListingTests.test_degraded_entries_are_isolated_and_symlink_project_dirs_skipped) ... ok
test_empty_projects_state_returns_documented_ok_payload (dashboard.tests.test_projects_api.ProjectsListingTests.test_empty_projects_state_returns_documented_ok_payload) ... ok
test_healthy_listing_exact_fields_counts_readiness_order_and_envelope (dashboard.tests.test_projects_api.ProjectsListingTests.test_healthy_listing_exact_fields_counts_readiness_order_and_envelope) ... ok
test_listing_never_creates_adapter_or_spawns_orchctl (dashboard.tests.test_projects_api.ProjectsListingTests.test_listing_never_creates_adapter_or_spawns_orchctl) ... ok
test_listing_redacts_and_bounds_title_and_idea_summary (dashboard.tests.test_projects_api.ProjectsListingTests.test_listing_redacts_and_bounds_title_and_idea_summary) ... ok
test_readiness_health_precedence_and_missing_lock_unknown (dashboard.tests.test_projects_api.ProjectsListingTests.test_readiness_health_precedence_and_missing_lock_unknown) ... ok
test_unreadable_state_and_config_entries_are_isolated (dashboard.tests.test_projects_api.ProjectsListingTests.test_unreadable_state_and_config_entries_are_isolated) ... ok
test_dynamic_session_segment_detail_keys_omitted_and_free_text_scrubbed (dashboard.tests.test_redaction.ErrorsSessionSanitizationTests.test_dynamic_session_segment_detail_keys_omitted_and_free_text_scrubbed) ... ok
test_error_envelope_scrubs_keyed_text_and_dynamic_detail_session_keys (dashboard.tests.test_redaction.ErrorsSessionSanitizationTests.test_error_envelope_scrubs_keyed_text_and_dynamic_detail_session_keys) ... ok
test_free_text_scrubs_all_session_identity_keys_and_plain_ids (dashboard.tests.test_redaction.ErrorsSessionSanitizationTests.test_free_text_scrubs_all_session_identity_keys_and_plain_ids) ... ok
test_repeated_separated_exact_token_paths_redacted_idempotently (dashboard.tests.test_redaction.ErrorsSessionSanitizationTests.test_repeated_separated_exact_token_paths_redacted_idempotently) ... ok
test_adversarial_prefix_ordered_shapes_scale_linearly_and_stay_bounded (dashboard.tests.test_redaction.RedactionLongLinePerformanceTests.test_adversarial_prefix_ordered_shapes_scale_linearly_and_stay_bounded) ... ok
test_long_unbroken_lines_complete_within_budget_across_entry_points (dashboard.tests.test_redaction.RedactionLongLinePerformanceTests.test_long_unbroken_lines_complete_within_budget_across_entry_points) ... ok
test_near_cap_markdown_line_preserves_canaries_structure_and_budget (dashboard.tests.test_redaction.RedactionLongLinePerformanceTests.test_near_cap_markdown_line_preserves_canaries_structure_and_budget) ... ok
test_repeated_separated_exact_token_paths_redacted_and_scale_linearly (dashboard.tests.test_redaction.RedactionLongLinePerformanceTests.test_repeated_separated_exact_token_paths_redacted_and_scale_linearly) ... ok
test_canary_absence_across_structured_text_and_markdown_boundaries (dashboard.tests.test_redaction.RedactionSafetyTests.test_canary_absence_across_structured_text_and_markdown_boundaries) ... ok
test_functions_are_deterministic_and_pure (dashboard.tests.test_redaction.RedactionSafetyTests.test_functions_are_deterministic_and_pure) ... ok
test_module_has_no_file_io_subprocess_or_environment_access (dashboard.tests.test_redaction.RedactionSafetyTests.test_module_has_no_file_io_subprocess_or_environment_access) ... ok
test_redaction_and_scrubbing_are_idempotent (dashboard.tests.test_redaction.RedactionSafetyTests.test_redaction_and_scrubbing_are_idempotent) ... ok
test_all_session_like_keys_redact_ses_and_non_ses_values (dashboard.tests.test_redaction.RedactionStructureTests.test_all_session_like_keys_redact_ses_and_non_ses_values) ... ok
test_dict_keys_containing_session_or_token_values_are_redacted (dashboard.tests.test_redaction.RedactionStructureTests.test_dict_keys_containing_session_or_token_values_are_redacted) ... ok
test_history_details_session_and_nested_event_shapes (dashboard.tests.test_redaction.RedactionStructureTests.test_history_details_session_and_nested_event_shapes) ... ok
test_observations_delegations_tasks_reviews_migrations_violations_findings_failures (dashboard.tests.test_redaction.RedactionStructureTests.test_observations_delegations_tasks_reviews_migrations_violations_findings_failures) ... ok
test_session_prefix_redacted_in_nested_objects_lists_and_strings (dashboard.tests.test_redaction.RedactionStructureTests.test_session_prefix_redacted_in_nested_objects_lists_and_strings) ... ok
test_session_segment_dynamic_keys_are_detected_and_redacted (dashboard.tests.test_redaction.RedactionStructureTests.test_session_segment_dynamic_keys_are_detected_and_redacted) ... ok
test_token_value_hash_path_fields_omitted_entirely (dashboard.tests.test_redaction.RedactionStructureTests.test_token_value_hash_path_fields_omitted_entirely) ... ok
test_accepted_residual_unlabeled_hex_only_in_token_context (dashboard.tests.test_redaction.RedactionTextTests.test_accepted_residual_unlabeled_hex_only_in_token_context) ... ok
test_engine_text_handles_empty_and_bytes (dashboard.tests.test_redaction.RedactionTextTests.test_engine_text_handles_empty_and_bytes) ... ok
test_free_text_dynamic_session_segment_keys_are_redacted (dashboard.tests.test_redaction.RedactionTextTests.test_free_text_dynamic_session_segment_keys_are_redacted) ... ok
test_generic_absolute_paths_scrubbed_but_relative_and_api_paths_preserved (dashboard.tests.test_redaction.RedactionTextTests.test_generic_absolute_paths_scrubbed_but_relative_and_api_paths_preserved) ... ok
test_markdown_redacts_sessions_tokens_and_absolute_paths_preserving_structure (dashboard.tests.test_redaction.RedactionTextTests.test_markdown_redacts_sessions_tokens_and_absolute_paths_preserving_structure) ... ok
test_session_pair_and_list_text_redaction (dashboard.tests.test_redaction.RedactionTextTests.test_session_pair_and_list_text_redaction) ... ok
test_token_paths_and_token_hashes_values_scrubbed_from_text (dashboard.tests.test_redaction.RedactionTextTests.test_token_paths_and_token_hashes_values_scrubbed_from_text) ... ok
test_traceback_raw_stderr_and_log_strings_scrubbed (dashboard.tests.test_redaction.RedactionTextTests.test_traceback_raw_stderr_and_log_strings_scrubbed) ... ok
test_broker_close_and_context_manager_cleanup (dashboard.tests.test_sse.BrokerLifecycleTests.test_broker_close_and_context_manager_cleanup) ... ok
test_connected_is_always_sent_with_epoch_revision_sequence_and_retry (dashboard.tests.test_sse.BrokerLifecycleTests.test_connected_is_always_sent_with_epoch_revision_sequence_and_retry) ... ok
test_heartbeat_timing_state_change_resets_idle_and_no_duplicate_heartbeat (dashboard.tests.test_sse.BrokerLifecycleTests.test_heartbeat_timing_state_change_resets_idle_and_no_duplicate_heartbeat) ... ok
test_no_replay_on_reconnect_and_restart_epoch_semantics (dashboard.tests.test_sse.BrokerLifecycleTests.test_no_replay_on_reconnect_and_restart_epoch_semantics) ... ok
test_read_failure_retains_revision_emits_nothing_and_heartbeat_continues (dashboard.tests.test_sse.BrokerLifecycleTests.test_read_failure_retains_revision_emits_nothing_and_heartbeat_continues) ... ok
test_same_instance_last_event_id_skip_and_foreign_epoch_ignored (dashboard.tests.test_sse.BrokerLifecycleTests.test_same_instance_last_event_id_skip_and_foreign_epoch_ignored) ... ok
test_state_changed_only_on_revision_change_with_hints_history_and_sequence (dashboard.tests.test_sse.BrokerLifecycleTests.test_state_changed_only_on_revision_change_with_hints_history_and_sequence) ... ok
test_connection_cap_32_structured_503_and_per_project_isolation (dashboard.tests.test_sse.CapacityAndEvictionTests.test_connection_cap_32_structured_503_and_per_project_isolation) ... ok
test_evict_one_subscriber_keeps_other_and_metadata (dashboard.tests.test_sse.CapacityAndEvictionTests.test_evict_one_subscriber_keeps_other_and_metadata) ... ok
test_slow_subscriber_queue_overflow_is_evicted_with_hook (dashboard.tests.test_sse.CapacityAndEvictionTests.test_slow_subscriber_queue_overflow_is_evicted_with_hook) ... ok
test_write_timeout_hook_evicts_last_subscriber_and_stops_poller (dashboard.tests.test_sse.CapacityAndEvictionTests.test_write_timeout_hook_evicts_last_subscriber_and_stops_poller) ... ok
test_domain_hint_diff_is_sorted_and_filtered (dashboard.tests.test_sse.ContractsAndFramingTests.test_domain_hint_diff_is_sorted_and_filtered) ... ok
test_frame_formatting_and_field_sets (dashboard.tests.test_sse.ContractsAndFramingTests.test_frame_formatting_and_field_sets) ... ok
test_headers_and_constants_match_contract (dashboard.tests.test_sse.ContractsAndFramingTests.test_headers_and_constants_match_contract) ... ok
test_metadata_from_state_maps_every_domain_tag_compactly (dashboard.tests.test_sse.ContractsAndFramingTests.test_metadata_from_state_maps_every_domain_tag_compactly) ... ok
test_parse_last_event_id_valid_and_malformed (dashboard.tests.test_sse.ContractsAndFramingTests.test_parse_last_event_id_valid_and_malformed) ... ok
test_connect_error_mapping_does_not_leak_channel_or_path (dashboard.tests.test_sse.RealStoreIsolationAndSafetyTests.test_connect_error_mapping_does_not_leak_channel_or_path) ... ok
test_no_persistent_store_file_writes_or_forbidden_imports (dashboard.tests.test_sse.RealStoreIsolationAndSafetyTests.test_no_persistent_store_file_writes_or_forbidden_imports) ... ok
test_project_isolation_sequences_reads_and_revisions_with_real_store (dashboard.tests.test_sse.RealStoreIsolationAndSafetyTests.test_project_isolation_sequences_reads_and_revisions_with_real_store) ... ok
test_redaction_canary_frames_and_metadata_contain_no_sensitive_data (dashboard.tests.test_sse.RealStoreIsolationAndSafetyTests.test_redaction_canary_frames_and_metadata_contain_no_sensitive_data) ... ok
test_symlinked_intermediate_path_component_maps_to_project_not_found_without_retention (dashboard.tests.test_sse.RealStoreIsolationAndSafetyTests.test_symlinked_intermediate_path_component_maps_to_project_not_found_without_retention) ... ok
test_symlinked_project_directory_maps_to_project_not_found_without_retention (dashboard.tests.test_sse.RealStoreIsolationAndSafetyTests.test_symlinked_project_directory_maps_to_project_not_found_without_retention) ... ok
test_symlinked_state_file_maps_to_project_not_found_without_retention (dashboard.tests.test_sse.RealStoreIsolationAndSafetyTests.test_symlinked_state_file_maps_to_project_not_found_without_retention) ... ok
test_n_subscribers_cause_at_most_one_shared_read_per_interval (dashboard.tests.test_sse.SharedPollerTests.test_n_subscribers_cause_at_most_one_shared_read_per_interval) ... ok
test_real_auto_poller_bounds_read_rate_and_single_live_thread (dashboard.tests.test_sse.SharedPollerTests.test_real_auto_poller_bounds_read_rate_and_single_live_thread) ... ok
test_real_shared_poller_fans_out_and_stops_after_last_unsubscribe (dashboard.tests.test_sse.SharedPollerTests.test_real_shared_poller_fans_out_and_stops_after_last_unsubscribe) ... ok

----------------------------------------------------------------------
Ran 398 tests in 166.816s

OK

  [PASS] browser.reflow320.aria_live.initial_load_suppressed: initial=""
  [PASS] browser.reflow320.aria_live.refresh_announced: applied=true text="Dashboard updated: activity."
  [PASS] browser.reflow320.aria_live.no_dropped_announcements: {"channel":"polite","ariaLive":"polite","initialLoad":false,"queue":[],"queueLength":0,"maxQueue":4,"minIntervalMs":1000,"lastAnnounceAt":1798723967426,"suppressedInitial":0,"coalesced":0,"dropped":0,"connectionState":null,"lastAnnouncedConnection":null,"lastText":"Dashboard updated: activity."}
  [PASS] browser.reflow320.focus_visible.skip_link: active=true focus=true fv=true outline=solid/3px
  [PASS] browser.reflow320.skip_link.keyboard_reachable_and_visible_on_focus: top=8.0 h=44.0 transform=matrix(1, 0, 0, 1, 0, 8)
  [PASS] browser.reflow320.skip_link.focuses_main: active=main#main-content.app-main
  [PASS] browser.reflow320.skip_link.preserves_route: hash=#/projects/fixture-project/overview route=#/projects/fixture-project/overview
  [PASS] browser.reflow320.skip_link.fragment_hash_ignored: hash=#main-content route=#/projects/fixture-project/overview
  [PASS] browser.reflow320.skip_link.markdown_fragment_hash_ignored: hash=#section-note route=#/projects/fixture-project/overview
  [PASS] browser.reflow320.connection.initial_idle_hidden: status=idle hidden=true
  [PASS] browser.reflow320.connection.connected: status=connected bannerHidden=true banner=""
  [PASS] browser.reflow320.connection.reconnecting: status=reconnecting bannerHidden=false banner="Live updates are reconnecting. Displayed data may be stale until the connection is restore"
  [PASS] browser.reflow320.connection.polling: status=polling bannerHidden=false banner="Live stream unavailable; polling for updates automatically."
  [PASS] browser.reflow320.connection.disconnected: status=disconnected bannerHidden=false banner="Live updates are disconnected. Displayed data may be stale. Reconnect to the local dashboa"
  [PASS] browser.reflow320.view.overview.aria_current: tabs=1 tab=true project=true breadcrumb=1
  [PASS] browser.reflow320.view.overview.target_sizes_24px: checked=21; 
  [PASS] browser.reflow320.view.overview.reflow_no_horizontal_scroll: innerWidth=320 docClient=305 docScroll=305 bodyScroll=305
  [PASS] browser.reflow320.view.overview.freshness_surface: 9 rows; 
  [PASS] browser.reflow320.view.projects.aria_current: tabs=0 projects=0 breadcrumb=1
  [PASS] browser.reflow320.view.projects.target_sizes_24px: checked=6; 
  [PASS] browser.reflow320.view.projects.reflow_no_horizontal_scroll: innerWidth=320 docClient=305 docScroll=305 bodyScroll=305
  [PASS] browser.reflow320.view.projects.freshness_surface: 6 rows; 
  [PASS] browser.reflow320.view.health.aria_current: tabs=1 tab=true project=true breadcrumb=1
  [PASS] browser.reflow320.view.health.target_sizes_24px: checked=15; 
  [PASS] browser.reflow320.view.health.reflow_no_horizontal_scroll: innerWidth=320 docClient=305 docScroll=305 bodyScroll=305
  [PASS] browser.reflow320.view.health.freshness_surface: 9 rows; 
  [PASS] browser.reflow320.focus_visible.health_button: button="Refetch health" active=true fv=true outline=solid/3px
  [PASS] browser.reflow320.view.model-lock.aria_current: tabs=1 tab=true project=true breadcrumb=1
  [PASS] browser.reflow320.view.model-lock.target_sizes_24px: checked=17; 
  [PASS] browser.reflow320.view.model-lock.reflow_no_horizontal_scroll: innerWidth=320 docClient=305 docScroll=305 bodyScroll=305
  [PASS] browser.reflow320.view.agents.aria_current: tabs=1 tab=true project=true breadcrumb=1
  [PASS] browser.reflow320.view.agents.target_sizes_24px: checked=47; 
  [PASS] browser.reflow320.view.agents.reflow_no_horizontal_scroll: innerWidth=320 docClient=305 docScroll=305 bodyScroll=305
  [PASS] browser.reflow320.view.agents.freshness_surface: 11 rows; 
  [PASS] browser.reflow320.view.delegations.aria_current: tabs=1 tab=true project=true breadcrumb=1
  [PASS] browser.reflow320.view.delegations.target_sizes_24px: checked=20; 
  [PASS] browser.reflow320.view.delegations.reflow_no_horizontal_scroll: innerWidth=320 docClient=305 docScroll=305 bodyScroll=305
  [PASS] browser.reflow320.view.activity.aria_current: tabs=1 tab=true project=true breadcrumb=1
  [PASS] browser.reflow320.view.activity.target_sizes_24px: checked=33; 
  [PASS] browser.reflow320.view.activity.reflow_no_horizontal_scroll: innerWidth=320 docClient=305 docScroll=305 bodyScroll=305
  [PASS] browser.reflow320.view.documents.aria_current: tabs=1 tab=true project=true breadcrumb=1
  [PASS] browser.reflow320.view.documents.target_sizes_24px: checked=53; 
  [PASS] browser.reflow320.view.documents.reflow_no_horizontal_scroll: innerWidth=320 docClient=305 docScroll=305 bodyScroll=305
  [PASS] browser.reflow320.focus_visible.documents_button: button="ARCHITECTURE — ARCHITECTURE.md" active=true fv=true outline=solid/3px
  [PASS] browser.reflow320.documents.reader_heading_hierarchy: h4,h4
  [PASS] browser.reflow320.documents.content_heading_monotonic: h4
  [PASS] browser.reflow320.documents.content_label_non_heading: p:Document content
  [PASS] browser.reflow320.documents.content_region_labelled: role=region labelledby=vc-document-content-heading target=h4
  [PASS] browser.reflow320.documents.reader_derived_limitation: revisionText=true derived=true
  [PASS] browser.reflow320.documents.reader.target_sizes_24px: checked=54; 
  [PASS] browser.reflow320.documents.reader.reflow_no_horizontal_scroll: innerWidth=320 docClient=305 docScroll=305 bodyScroll=305
  [PASS] browser.reflow320.contrast.contrast_text_aa: samples=81 min=5.23 failures=
  [PASS] browser.reflow320.contrast.contrast_focus_non_text: focus ratios=6.41,6.70,6.12
  [PASS] browser.served_shell_summary: [{"fail": 0, "name": "desktop1280", "pass": 124, "viewport": "1280x900@1.0"}, {"fail": 0, "name": "zoom200_640", "pass": 124, "viewport": "640x450@2.0"}, {"fail": 0, "name": "reflow320", "pass": 124, "viewport": "320x800@1.0"}]
```

End of Appendix A — verbatim captured full-suite output (`Ran 398 tests in 166.816s`, `OK`).
