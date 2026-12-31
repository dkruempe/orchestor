# Phase 3 Acceptance Evidence (T-032, refreshed by T-065)

- **Project:** `20261230-phase-2-phase-3-autonomous-orche`
- **Task:** T-065 — refresh Phase 3 acceptance/accessibility evidence after T-064 with corrected
  performance methodology, traceability/citation/count accuracy and honest limitations
  (originating artifact T-032)
- **Wave:** W7
- **Agent profile:** `integration-engineer`
- **Date:** 2026-12-31
- **Owned artifact:** `dashboard/evidence/phase3-acceptance.md` (this file only; the
  task result JSON under `.autonomous/.../RESULTS/` is the required result artifact)
- **Overall classification:** **PHASE 3 EVIDENCE COMPLETE — VERIFIED WITH DOCUMENTED
  TOOLING LIMITATIONS AND RESIDUAL LOW ADVISORIES; READY FOR INDEPENDENT W7 GEN2 REVIEW
  GATES** (no self-certification of acceptance; W7 gen1 performance review failed on the
  filter-update false pass F-447, which T-064 fixed; independent W7 gen2
  code/testing/security/performance/UX reviews have not run and remain required; final
  acceptance remains W8/T-035)

This artifact aggregates the executed Phase 3 backend, contract, security, frontend
Node-wrapper, accessibility, performance and preflight results, and maps FR-011 Phase 3
payload cases, FR-012..FR-022, FR-026, FR-028, the relevant NFRs and US-006..US-011 plus
US-013 to concrete tests/evidence with honest gaps. It reflects T-064's corrected
selective-query filter-update methodology/results and fresh performance numbers; the
previous `filter_ui_update_300_tasks` p95 4.965 ms cache-skipped false pass is removed and
not claimed. It does **not** modify production code, test modules, other evidence files,
design documents, `PLANNING/discovery.json` or `.autonomous` project state. Only the two
owned evidence files (`dashboard/evidence/phase3-acceptance.md`,
`dashboard/evidence/accessibility.md`) were edited by T-065 (plus the required result
JSON).

---

## 1. Environment, tooling and preflight

Environment and preflight facts were collected read-only by `dashboard/tests/preflight.py`
via `collect_preflight()` (and re-observed by the Phase 2/3 accessibility, performance and
preflight tests in this run); no installs, network or repository writes were performed.
Fresh T-065 preflight execution: `python3 -m unittest dashboard.tests.test_fixtures.PreflightTests -v`
exited 0 (`Ran 3 tests in 0.613s`, `OK`).

| Item | Recorded value |
| --- | --- |
| Repository / CWD | `/home/dominik/orchestor` |
| Platform | Linux `6.12.116+deb13-amd64`, x86_64, 4 CPUs |
| Python | CPython `3.13.5` (standard-library-only runtime) |
| Node.js | `v24.24.0` (`major=24`; built-in `node:test` runner available; Q-001 ANSWERED) |
| Browsers (preflight) | `chromium` → Chromium `156.0.8078.159` (driven headless via stdlib CDP in T-031/T-064/T-065); `firefox`/`firefox-esr` → Mozilla Firefox `153.9.0esr` (detected, **not driven**) |
| Accessibility scanners | none: `axe`/`pa11y` binaries absent; Python `playwright` and `axe_selenium_python` modules absent |
| Preflight safety flags | `read_only=true`, `installs_performed=false`, `network_used=false`, `writes_performed=false` |
| Contract baseline | `docs/dashboard-api.md` (contract version 1, API `v1`, dashboard `1.0.0`) |
| Temp roots | `/tmp/opencode` / `tempfile.TemporaryDirectory`; isolated and cleaned on exit |
| Full Python suite skip note | T-065 fresh: `Ran 491 tests in 219.049s` / `OK (skipped=3)` → 488 passed, 3 skipped of 491. The 3 skips are the intentional default-only `DefaultPerformanceEvidenceTests` filled by the explicit T-064 default run recorded in `performance.md` (T-031/T-032 recorded 490 tests = 487 passed + 3 skipped before T-064 added the headless perf-harness test) |

### 1.1 Open-question status (Q-001, Q-002, Q-004, Q-005, Q-006)

| Question | Status | Evidence / detail |
| --- | --- | --- |
| **Q-001** Node.js availability | **ANSWERED** | Node `v24.24.0` major 24; `node:test` available. Fresh T-065 run `node --test dashboard/tests/frontend/node/*.test.mjs` passed **192/192** (0 fail, 0 skipped). |
| **Q-002** Headless browser / a11y tooling | **ANSWERED — partial availability** | Chromium 156 and Firefox 153.9.0esr are preinstalled; Firefox was not driven. `axe`/`pa11y`/Playwright absent; nothing installed. Real-browser evidence uses headless Chromium over loopback CDP + static checks + shared Node/harness cases (see `accessibility.md` §1/§8.1). |
| **Q-003** Live session liveness | **DEFERRED_OUT_OF_SCOPE** (preflight) | Freshness is evidence-age based only; no OpenCode session-API liveness call; ACTIVE never proves liveness. |
| **Q-004** Budgets hold on target machine | **MEASUREMENT COMPLETE — 35/35 budgets PASS (T-064 fresh default run); `PLANNING/discovery.json` still `PENDING_MEASUREMENT` (immutable/not edited)** | `performance.md` records report timestamp `2026-12-31T20:05:47+00:00`, runtime 40,536.614 ms, **35/35 metrics pass, 0 miss, 0 unverified**; `q004_status`: `measurement_complete: true`, `all_budgets_met: true`, `missed_budget_ids: []`, `unverified_ids: []`, `discovery_status: "PENDING_MEASUREMENT"`, `discovery_read_performed: false`, `discovery_file_modified: false`, `discovery_status_caveat` (immutable caveat). `PLANNING/discovery.json` was not edited (outside T-064/T-065 ownership; discovery is immutable/read-only). Recommended action: orchestrator/planner/final governance reconciles Q-004 to `ANSWERED`/`PASS` referencing `performance.md` and this artifact after review, without T-065 editing discovery. |
| **Q-005** Overview avoids per-project `orchctl validate` | **DESIGNED** | `/api/projects` derives lightweight readiness from canonical `state.json` only (no spawn); `/health` is authoritative and lazy per project revision. Covered by Phase 2 listing tests + `test_performance` no-eager-health-reads instrumentation (fresh T-064 health p95 1.734/1.623 ms with 0 eager state reads). |
| **Q-006** State-write race presentation | **DESIGNED** | Atomic single-read snapshot, derived Markdown labeled non-authoritative and fetched independently, health cache keyed to state revision + input fingerprint. Covered by Phase 2 store/health/cache tests and Phase 3 revision/envelope tests. |

See [`accessibility.md`](accessibility.md) §1 and `dashboard/tests/preflight.py`.

---

## 2. Executed commands, exit codes and results (fresh T-065 session)

All commands ran from `/home/dominik/orchestor` in this T-065 session on 2026-12-31.

### 2.1 Restricted-shell rejections (honest record; not claimed as run)

The canonical no-bytecode prefixed forms were attempted and **rejected by the restricted
shell before execution**:

| Attempted command | Outcome |
| --- | --- |
| `PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest dashboard.tests.test_workflow_api dashboard.tests.test_phase3_routes dashboard.tests.test_phase3_integration dashboard.tests.test_phase3_security -v` | **rejected** — `{"error":{"type":"permission.rejected","message":"Permission denied: shell"}}`; **not executed** |
| `PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s dashboard/tests -t . -v` | **rejected** — `{"error":{"type":"permission.rejected","message":"Permission denied: shell"}}`; **not executed** |

Per the documented restricted-shell fallback, all Python verification below used the
allowlisted plain `python3 -m unittest ...` form. Test modules set
`sys.dont_write_bytecode = True` and register dashboard-only bytecode cleanup; the
post-run directory listing confirmed no `__pycache__`/`.pyc`/`.pyo` under `dashboard/` or
`dashboard/tests/`. **No prefixed command is claimed to have run.**

### 2.2 Executed verification commands (fresh T-065 results)

| # | Command (as actually executed) | Exit | Captured result / summary |
| --- | --- | ---: | --- |
| 1 | `python3 -m unittest dashboard.tests.test_workflow_api dashboard.tests.test_phase3_routes dashboard.tests.test_phase3_integration dashboard.tests.test_phase3_security -v` | **0** | `Ran 60 tests in 10.374s` / `OK` — 25 `test_workflow_api` + 11 `test_phase3_routes` + 17 `test_phase3_integration` + 7 `test_phase3_security`; all Phase 3 backend contract/workflow/task/reviews/scale/security/gate-parity tests passed |
| 2 | `node --test dashboard/tests/frontend/node/*.test.mjs` | **0** | `tests 192`, `pass 192`, `fail 0`, `cancelled 0`, `skipped 0`, `todo 0`, `duration_ms 4474.298575`. Includes Phase 3 dag, drawer-viewport, filter-ui, workflow-view wrappers plus retained Phase 2 wrappers. Emitted `WORKFLOW_RENDER_PERF` (domElements 965, integratedRenderMs 56.323460, measuredWallMs 56.525) and `WORKFLOW_FILTER_INTEGRATION_PERF` (defaultExpanded graphDom 960 / table 1051 / fullView 2324 / bestWallMs 43.165 / medianWallMs 54.293; collapsed graphDom 921 / table 1051 / fullView 2285 / bestWallMs 40.609 / medianWallMs 40.908; progressive graphDom 189 / table 1051 / fullView 1554 / bestWallMs 15.884 / medianWallMs 16.153; all <100 ms, caps 1200/3000). This Node wrapper integration test queries `Common objective`/empty (`totalTaskRows 299`); the T-064 benchmark in `performance.md` uses the stricter selective 150/60 workload below. |
| 3 | `python3 -m unittest dashboard.tests.test_accessibility_static -q` | **0** | `Ran 20 tests in 28.082s` / `OK`; `Phase 3 real-browser accessibility checks: PASS (102 passed, 0 failed, 102 total; served=85 harness=17)`; `[HARNESS] {"failed": 0, "passed": 168, "state": "pass", "statusText": "PASS (168/168)", "total": 168} failures=[]`; modes `desktop1280` (1280x900@1), `zoom200_640` (640x450@2), `reflow320` (320x800@1) all pass; payload result `{"allowedScripts": 0, "anchors": ["#workflow-task-table"], "badAnchors": [], "badAttributes": [], "badUrls": [], "forbiddenTags": [], "missingInert": []}`; 4 observation entries recorded (connection state, pager focus/aria-rowindex, pager last page, compact-overview label bbox) |
| 4 | `python3 -m unittest dashboard.tests.test_phase2_accessibility -q` | **0** | `Ran 11 tests in 20.350s` / `OK`; `Phase 2 accessibility checks: PASS (475 passed, 0 failed, 0 gaps, 0 skipped, 475 total)`; `browser.served_shell_summary` desktop1280/zoom200_640/reflow320 each `pass=124 fail=0`; Phase 2 Node wrappers `tests=121 pass=121 fail=0` |
| 5 | `python3 -m unittest dashboard.tests.test_performance -v` | **0** | `Ran 13 tests in 14.822s` / `OK (skipped=3)` — quick performance validation (schema/ceilings/methodology/selective filter-update/DOM/long-objective/snapshot safety/harness/measure_layout/evidence coverage); 3 skips are the default-only evidence class run explicitly in T-064 (`performance.md` 35/35 pass). Fresh `PERF_HARNESS_BROWSER`: PASS, Chromium, 7 checks, layout p95 **10.3 ms**, render worst-mode p95 **60.5 ms**, expanded DOM 965/p95 60.5/max 94.2, collapsed DOM 106/p95 4.2/max 4.8, progressive DOM 189/p95 14.4/max 15.4 (T-064 recorded 9.0/68.9 ms in its session; both PASS). Default full benchmark was **not** rerun by T-065 |
| 6 | `python3 -m unittest dashboard.tests.test_fixtures.PreflightTests -v` | **0** | `Ran 3 tests in 0.613s` / `OK` (`test_collect_preflight_structure_and_q_evidence`, `test_preflight_cli_exits_zero_and_writes_nothing`, `test_preflight_source_has_no_write_or_network_operations`) |
| 7 | `python3 -m unittest discover -s dashboard/tests -t . -v` | **0** | `Ran 491 tests in 219.049s` / `OK (skipped=3)` — full discovered dashboard Python suite (Phase 2 + Phase 3 backend/integration/security/frontend-harness/performance/accessibility incl. the 20-test accessibility module and T-064 headless perf-harness test); 488 passed, 3 intentional default-only perf skips; served-shell summary 0 failures all modes |
| 8 | `ls -la dashboard dashboard/tests dashboard/tests/frontend dashboard/evidence` | **0** | Only expected source/test/evidence files; no `__pycache__`, `.pyc` or `.pyo` under `dashboard/` or `dashboard/tests/`; evidence files present (`accessibility.md`, `performance.md`, `phase2-acceptance.md`, `phase2-accessibility.md`, `phase2-performance.md`, `phase3-acceptance.md`, `w4-remediation-verification.md`) |
| 9 | `ls -la /tmp/opencode/node-test.tap` | **0** | Leftover T-031 diagnostic TAP file exists outside the repository: 52,292 bytes, mtime 31 Dec 20:22. T-065 does not claim to remove it and did not recreate it; it is outside the repository/owned paths and is acknowledged in `accessibility.md` §3/§8.1 |

### 2.3 Referenced evidence not re-run by T-065 (honest scope)

- **Default-mode performance benchmark (T-064, fresh):** `dashboard/evidence/performance.md`
  records the fresh default run at report timestamp `2026-12-31T20:05:47+00:00`, runtime
  **40,536.614 ms**, **35 metrics: 35 pass, 0 miss, 0 unverified**, with the corrected
  selective-query filter-update methodology (details in §3.3/§4). T-064's own result
  recorded `python3 -m unittest dashboard.tests.test_performance -v` → `Ran 13 tests in
  14.435s` / `OK (skipped=3)`, `DefaultPerformanceEvidenceTests` → `Ran 3 tests in
  40.860s` / `OK`, Node 192/192, full suite `Ran 491 tests in 219.430s` / `OK
  (skipped=3)`. The historical mismatch between T-030 evidence 11.533s and result 11.832s
  is superseded by T-064's refreshed performance.md (14.435s from its result) and T-065's
  fresh 14.822s run; no 11.533s timing claim remains. T-064 faced environment-sensitive
  `workflow_endpoint` variance (two earlier default runs missed at p95 525.303/530.294 ms
  before the recorded 418.241 ms pass; budget 500 ms); this is recorded honestly as a
  residual risk and the only documented allowed default-mode miss allowance (with
  failures+mitigation), never a cache-skip or skipped measurement.
- **Accessibility real-browser/CDP checks (T-031 baseline, re-run fresh by command #3):**
  `dashboard/evidence/accessibility.md` is refreshed by T-065 with exact assertion vs
  observation counts, sample sizes, command rows and/gaps; command #3 re-ran it
  (102/102 browser checks = 98 failing-capable assertions + 4 observations, 168/168
  harness shared cases) and command #4 re-ran Phase 2 accessibility (475/0 gaps).
- **Existing orchestration suite / smoke lifecycle / governance verifiers:
  deferred to W8/T-035** (not run by T-065; no protected or orchestration files were
  touched). PLAN.md regression/verification commands remain owned by W8/T-035.
- T-065 did **not** re-run T-023..T-031/T-060..T-064 task-owned suites individually beyond
  the fresh target suites in command #1, Node wrappers in #2, accessibility in #3/#4,
  performance quick in #5, preflight in #6, full discovery in #7 and directory/TAP checks
  in #8/#9. T-064's refreshed performance.md is cited for the default benchmark.

---

## 3. Phase 3 fixtures, sizes and status distributions

Fixtures are deterministic temporary-root fixtures built by `dashboard/tests/fixtures.py`
(T-006), validated with a copied real `orchestration/orchctl.py validate` (exit 0,
`ok:true`, errors `[]`), never touching real `.autonomous` state or real token/secret
files. The checked-in canonical `dashboard/tests/fixtures/scale-300.json` matches the
large fixture (see `phase2-acceptance.md` §1.1).

| Fixture | Projects | Tasks | Waves | Events | Reviews | Total state bytes | Max state bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 20-project aggregate | 20 | 395 | 39 | 2,513 | 217 | 2,332,040 | 1,563,604 |
| Large / `scale-300-project` | 1 | 300 | 20 | 2,000 | 65 | 1,563,604 | 1,563,604 |

### 3.1 Task status distribution

| Fixture | COMPLETED | IN_PROGRESS | PENDING | FAILED | BLOCKED |
| --- | ---: | ---: | ---: | ---: | ---: |
| 20-project aggregate (395 tasks) | 305 | 20 | 30 | 20 | 20 |
| Large fixture (300 tasks) | 286 | 1 | 11 | 1 | 1 |

### 3.2 Wave status distribution

| Fixture | ACCEPTED | IN_PROGRESS |
| --- | ---: | ---: |
| 20-project aggregate (39 waves) | 19 | 20 |
| Large fixture (20 waves) | 19 | 1 |

### 3.3 Phase 3 scale fixture graph and freshness facts

- Large fixture: **300 nodes**, **20 waves** (W1..W20), **299 task dependency edges**,
  **19 wave edges**, **300 agent assignments**, **22 overrides**, **2,000 history events**.
- Large-fixture freshness counts (Node dag-model / canonical fixture): **285 COMPLETED,
  1 REVIEWING, 1 ACTIVE, 11 WAITING, 1 FAILED, 1 BLOCKED** (sums to 300); statuses match
  `fixture.counts.status`.
- Live Phase 3 payload sizes (300-task/20-wave fixture): `/workflow` **454,653 B**
  (≤1,048,576 B budget); `/tasks/T-001` **5,696 B** (≤131,072 B budget); `/reviews`
  **47,025 B**; retained `/agents` 284,056 B; `/documents` list 64,945 B (317 documents).
- 300-task/20-wave integrated view DOM: graph **965** elements in the integrated render
  expanded mode (view-render metric max graph **964**; cap 1,200); task+wave table
  **1,051** elements / table host **1,062** (cap 3,000); full view **2,551**; progressive
  (tight budget) 60 nodes / 40 edges / 8 lanes / 240 omitted / **189 DOM**.
- T-064 selective filter-update DOM (150/60 matched): graph DOM **514 / 244**; task+wave
  table DOM **881 / 779**; table host max **892**; full view max **1,933**; counters
  `graphRenderCount` 3→23, `tableUpdateCount` 3→23, `viewStateUpdates` 6→46; render mode
  `full` (see §4.2 FR-020 and `performance.md` "Selective filter-update methodology").
- T-061 long-objective bounded workload (300 tasks × 400-char objectives, temp-root clone):
  `/workflow` body **560,553 / 1,048,576 B** (headroom 488,023 B), p95 **488.906 ms**
  (<500 ms, mean 338.405 ms, max 510.775 ms slightly over budget); `node.objective`
  remains verbatim with no server-side length cap — residual limitation (not a failed
  budget in the bounded workload).

---

## 4. Phase 3 acceptance traceability

Legend:

- **PASS** — executed test/case/evidence directly demonstrates the criterion.
- **PASS (documented limitation)** — criterion is met with an explicit, disclosed
  tooling/measurement limitation recorded in §7/§8.
- **PARTIAL** — covered portion executed; remaining portion explicitly deferred/limited.
- **PENDING W7 REVIEW** — independent review verdict is required and not self-certified
  by T-065.
- **DEFERRED (T-035)** — final W8 documentation/regression/acceptance only.

Test references use the discovery module prefix `dashboard.tests.` (e.g.
`test_workflow_api.WorkflowCanonicalTests...` = `dashboard.tests.test_workflow_api...`).
Node references are wrapper/shared-case titles from
`node --test dashboard/tests/frontend/node/*.test.mjs` (fresh T-065: 192 pass, command #2).
Frontend/backend suites ran in command #1 (60 tests) and full discovery command #7
(491 tests, 488 passed + 3 skipped).

### 4.1 FR-011 Phase 3 payload / escaping cases (task-detail, review, workflow)

| Criterion (Phase 3 portion) | Status | Evidence |
| --- | --- | --- |
| Malicious task-detail, review/finding and workflow state strings (`<script>`, `onerror`/`onclick` event attributes, `javascript:`/`data:`/`vbscript:`/`file:` URLs, raw HTML/iframes) render as inert text/content in task detail, reviews and workflow graph/table/drawer | **PASS** | Node `workflow-view: malicious state fields render as inert text with no script/event attributes/dangerous URLs in graph, table, reviews and drawer (FR-011)`; drawer cases (`drawer safe text-only rendering`, `malformed ids`); `dag model/layout: escaping-safe labels for XSS and dangerous URL payloads`; `test_accessibility_static.Phase3StaticAccessibilityTests.test_08_no_unsafe_html_sinks_in_phase3_renderers`; `Phase3StaticAccessibilityTests.test_09_explicit_fr011_payload_rendering_drawer_and_reviews`; `test_phase3_security.Phase3MaliciousPayloadSecurityTests.test_frontend_workflow_drawer_review_static_sinks_and_case_evidence`, `test_malicious_task_review_fields_remain_inert_json_text_data`; real Chromium DOM `RealBrowserPhase3AccessibilityTests.test_03_served_payload_inertness_real_dom` (`allowedScripts=0`, `badAnchors=[]`, `badAttributes=[]`, `badUrls=[]`, `forbiddenTags=[]`, `missingInert=[]`, only anchor `#workflow-task-table`) |
| No unsafe HTML sinks / external resources / mutation controls in Phase 3 renderers; CSP defense-in-depth | **PASS** | `Phase3StaticAccessibilityTests.test_01_no_inline_external_resources_or_mutation_controls`, `test_08...`; Node `T-028 workflow modules...`, `T-027 modules...`, `filter UI JS sources...` static checks; `test_phase3_security` static scan of workflow/drawer/review modules; Phase 2 CSP/headers tests in full suite (`test_phase2_security.TransportSecurityTests...`) |
| Automated tests cover all malicious payload classes plus task-detail/review/activity escaping | **PASS** | Above Phase 3 cases + retained Phase 2 cases (`markdown`, `views-a/b/c`, `activity`, `documents`) recorded in `phase2-acceptance.md`; real Chromium payload inertness; `accessibility.md` §6 |

### 4.2 Functional requirements FR-012..FR-022

#### FR-012 — `GET /workflow` canonical Phase 3 DAG model

| AC | Status | Evidence |
| --- | --- | --- |
| 1. Fixture nodes, task edges, wave edges, wave order, current wave exactly match canonical state/plan JSON; no fabricated edges | **PASS** | `test_workflow_api.WorkflowCanonicalTests.test_workflow_matches_canonical_state_config_gates_freshness_and_revision`, `test_workflow_missing_dependencies_and_wave_dependencies_not_fabricated`; `LargeScaleWorkflowTests.test_workflow_scale_matches_canonical_scale_json_and_budget`; `test_phase3_routes.Phase3HttpTests.test_workflow_get_head_envelope_headers_etag_304_and_builder_parity`; `test_phase3_integration.Phase3HttpIntegrationTests.test_workflow_contract_values_envelope_revision_generated_at_cache_head`; Node `dag model: canonical 300-task/20-wave fixture counts, topology and required fields`, `dag model: deterministic normalization and no input mutation`, `dag layout: deterministic wave lanes...` |
| 2. Task/wave statuses, agent assignments, review gates present for every node/wave; no full session IDs/token data | **PASS** | `test_workflow_api` canonical fields; `test_phase3_security.Phase3CanarySecurityTests.test_canary_redacted_in_workflow_task_detail_and_reviews`; `test_workflow_api.WorkflowCanonicalTests.test_workflow_node_objective_canary_redaction_no_leak`; Node `workflow-view: mounts... rendering SVG DAG, indicators, current wave, synchronized tables, legends and review summaries` |
| 3. Project with no plan returns 200 empty nodes/edges with documented no-plan state | **PASS** | `WorkflowCanonicalTests.test_workflow_no_plan_empty_state_is_documented_200_payload`; `test_phase3_integration.Phase3HttpIntegrationTests.test_no_plan_empty_state_http`; Node `dag model: no-plan and empty states are explicit across model, layout and filters`; `workflow-view: loading/aria-busy, initial error/retry, refresh error notice and no-plan empty state` |
| 4. Deterministic response and state revision for stale-snapshot detection | **PASS** | `WorkflowCanonicalTests.test_workflow_revision_stable_and_changes_with_state_bytes`; deterministic repeat assertions in `test_phase3_integration` workflow contract; `test_phase3_routes` builder parity; Node deterministic normalization/no-input-mutation |

#### FR-013 — `GET /tasks/{taskId}` canonical task detail

| AC | Status | Evidence |
| --- | --- | --- |
| 1. Task detail matches canonical task fields and computed deps/dependents; related reviews/findings filtered accurately | **PASS** | `test_workflow_api.TaskDetailTests.test_task_detail_all_fr013_fields_deps_freshness_reviews_and_budget`, `test_task_detail_related_scopes_exclude_unrelated_wave`; `test_phase3_routes.Phase3HttpTests.test_task_detail_get_head_fields_etag_unknown_and_builder_parity`; `test_phase3_integration.Phase3HttpIntegrationTests.test_task_detail_contract_values_envelope_revision_generated_at_cache_head`; `LargeScaleWorkflowTests.test_task_detail_scale_payload_budget` |
| 2. Freshness state, derivation reason and last-evidence timestamp returned for the task | **PASS** | `TaskDetailTests.test_task_detail_freshness_states_and_injected_clock`; `test_phase3_integration.Phase3FreshnessIntegrationTests.test_freshness_parity_and_injected_clock_transitions`; Node task-drawer freshness cases; `accessibility.md` §4 (real-browser row/node freshness; drawer freshness itself covered by Node/static) |
| 3. Malformed/traversal-like/unknown task ids return 400/404 without filesystem access | **PASS** | `TaskDetailTests.test_task_detail_unknown_and_malformed_ids_400_404_without_file_access`, `test_task_detail_query_params_rejected_before_file_access`; `test_phase3_routes.Phase3HttpTests.test_parameter_validation_malformed_traversal_unknown_ids_no_file_access`; `test_phase3_integration.Phase3HttpIntegrationTests.test_malformed_traversal_unknown_ids_400_404_without_file_access` |
| 4. Session IDs/failure-session refs/raw result content redacted or omitted; no arbitrary path content returned | **PASS** | `TaskDetailTests.test_task_detail_redaction_canaries_and_raw_result_file_not_read`; `test_phase3_security.Phase3CanarySecurityTests.test_canary_redacted_in_workflow_task_detail_and_reviews`, `test_malformed_traversal_cross_project_security_headers_and_no_mutation`; `Phase3MaliciousPayloadSecurityTests` |

#### FR-014 — `GET /reviews` with filters and derived execution/final/planning gate scopes

| AC | Status | Evidence |
| --- | --- | --- |
| 1. Only current-scope reviews count toward gate PASS/missing/failed status across plan versions, wave generations and final rounds | **PASS** | `test_workflow_api.ReviewsApiTests.test_reviews_list_projection_gate_summary_ordering_envelope_and_filters`, `test_reviews_gate_scope_plan_versions_generations_and_final_rounds`; `test_phase3_integration.Phase3GateParityIntegrationTests.test_planning_gate_matches_orchctl_plan_approve_block_then_pass`, `test_execution_gate_matches_orchctl_wave_accept_block_then_pass`, `test_final_gate_matches_orchctl_project_accept_global_blocker` (parity with copied real `orchctl.py`; final gate currently verifies blocked outcome only — see §7.4 Low) |
| 2. Open blocking findings use configured blocking severities and list id/severity/status/redacted refs | **PASS** | `ReviewsApiTests.test_reviews_list_projection...`, `test_reviews_canary_redaction_and_record_field_projection`; `test_phase3_security` canary; `test_gates.GateScopingTests.*` in full suite |
| 3. Filters return accurate subsets; invalid values 400; unknown project 404 | **PASS** | `ReviewsApiTests.test_reviews_list_projection...`, `test_reviews_invalid_filters_and_unknown_duplicate_params_400`, `test_reviews_no_plan_and_unknown_project`; `test_phase3_routes.Phase3HttpTests.test_reviews_get_head_filters_and_invalid_parameters`; `test_phase3_integration.Phase3HttpIntegrationTests.test_reviews_contract_values_filters_gates_envelope_cache_head` |
| 4. Matches orchctl gate semantics without mutating state/duplicating enforcement | **PASS** | `Phase3GateParityIntegrationTests` three parity tests against copied real `orchctl plan-approve`/`wave-accept`/`project-accept`; `ReviewsApiTests.test_reviews_gate_scope...`; gate summaries delegated to `dashboard.gates.summarize_gates` (`test_gates` purity/scoping in full suite) |

#### FR-015 — Frontend shell/navigation/read-only indicators/states/same-origin assets

| AC | Status | Evidence |
| --- | --- | --- |
| 1. Each documented view renders from its API with loading/empty/structured-error states without blank page | **PASS** | Phase 2 views in `phase2-acceptance.md` §3.1 (FR-015); Phase 3 workflow: Node `workflow-view: mounts via shell API and renders...`, `loading/aria-busy, initial error/retry, refresh error notice and no-plan empty state`; `accessibility.md` real-browser workflow/Phase 2 view checks |
| 2. Visible read-only badge + localhost-only notice; no mutation buttons/forms/action controls | **PASS** | Node `shell: no mutation controls exist in HTML, CSS or JS`, `shell: index.html is CSP-compliant...`; Phase 3 static `Phase3StaticAccessibilityTests.test_01...`; real-browser shell badges (`accessibility.md` §4.1) |
| 3. Navigation keyboard operable with visible focus, semantic landmarks/headings; same-origin only | **PASS** | Node routes/shell/app/router cases (Phase 3 workflow route included); `Phase3StaticAccessibilityTests.test_02...`; real-browser keyboard walkthrough (skip link, tab traversal through project switcher/tabs to workflow controls and Documents tab Enter activation—no mouse; direct project-switcher link activation not separately driven) and same-origin resources (`accessibility.md` §4/§4.1) |
| 4. Unknown project/unreachable API shows accessible error + recovery hint | **PASS** | Node `app: unknown or missing project shows accessible error...`, `app: invalid route hash...`; `workflow-view: invalid project mount renders error state and unmount detaches root and listeners consistently`; backend structured 404/503 tests in full suite |

#### FR-016 — Live SSE updates, reconnection, fallback, preserved view state

| AC | Status | Evidence |
| --- | --- | --- |
| 1. Temp state mutation updates activity and workflow within 2 s without reload/lost view | **PASS (documented limitation)** | Backend Phase 2 SSE: `test_phase2_sse.RealOrchctlSseTests.test_real_orchctl_mutation_emits_state_changed_within_budget_no_duplicates` (in full suite); fresh T-064 `performance.md` SSE propagation max **827.545 ms** (p95 827.518 ms, n=20, <2000 ms; 4 subscribers × 5 real mutations, per-mutation max 703.049–827.545 ms). Workflow refresh: Node `workflow-view: SSE refresh preserves selection, filters, positions, focus and open drawer; updates statuses in place`, `workflow-view: optional SSE client refetch updates data, preserves selection/filters/focus and cleans up on unmount`; `sse` Node cases. **Limitation:** headless served-shell run settled to truthful polling fallback with 0 `/events` resources; real-browser EventSource reconnect was not driven (covered by Python SSE + Node sse-client + workflow-view refresh tests). |
| 2. Disconnect/restore shows connection state, refetches canonical data, avoids duplicate activity entries | **PASS** | Full-suite `test_phase2_sse.RealOrchctlSseTests.test_restart_epoch_reset_connected_and_refetch_semantics`, `test_reconnect_last_event_id_same_instance_skip_no_replay`; Node `sse: refetches on reconnect...`, `sse: suppresses duplicate sequences, stale epochs...`; `app` connection state tests; `accessibility.md` §4 connection banner states (`connected/reconnecting/polling/disconnected`) |
| 3. SSE updates do not steal focus, reset filters or close task detail; aria-live indicates update/connection | **PASS** | Node `workflow-view: SSE refresh preserves selection, filters, positions, focus and open drawer...`; `state: revision-aware refresh dedupes and preserves selection/focus/filters`, aria-live queue cases; `app` announcement tests; real-browser shell refresh announcement `dropped=0` (`accessibility.md` §4/§4.1) |
| 4. Reconnect bounded/backed off; UI usable when SSE unsupported or endpoint errors | **PASS** | Node `sse: bounded backoff uses retry guidance and stops after max attempts`, `falls back to bounded polling when EventSource is unsupported`, `errors start polling fallback...`, `stop cleans up...`, `coalesces rapid state_changed bursts...`; fresh T-064 SSE polling fallback p95 **68.817 ms** (<250 ms); real-browser polling banner truthful |

#### FR-017 — Nine-state deterministic freshness taxonomy

| AC | Status | Evidence |
| --- | --- | --- |
| 1. Deterministic unit tests produce all nine states incl. IN_PROGRESS ACTIVE/IDLE/STALE/UNKNOWN under injected clocks | **PASS** | Full-suite `test_freshness.*` (all nine states, boundaries, injected clock, fixture matrix); Phase 3 `Phase3FreshnessIntegrationTests.test_freshness_parity_and_injected_clock_transitions` (workflow node == task detail == `freshness.classify_freshness`; ACTIVE→IDLE at +121 s, STALE at +601 s over HTTP) |
| 2. IN_PROGRESS without session or fresh corroborating evidence never ACTIVE | **PASS** | `test_freshness.ModelAndViolationTests.test_in_progress_never_active_without_session_clean_model_or_fresh_evidence`; `Phase3FreshnessIntegrationTests.test_in_progress_without_session_is_unknown_never_active`; `test_workflow_api.WorkflowCanonicalTests.test_workflow_open_model_violation_marks_task_blocked_freshness` |
| 3. Boundary tests at active/stale TTL deterministic; missing/invalid timestamps → UNKNOWN with reason | **PASS** | Full-suite `test_freshness.BoundaryAndClockTests.test_ttl_boundaries_are_deterministic_default`, `test_custom_thresholds_boundaries_and_reporting`, `EvidenceSourceTests.test_missing_and_all_invalid_timestamps_yield_unknown`; `test_workflow_api.TaskDetailTests.test_task_detail_freshness_states_and_injected_clock` |
| 4. API and UI expose state + reason + last-evidence with text/icon cues; ACTIVE means fresh evidence not liveness | **PASS (documented sample/limitation)** | Phase 2/3 freshness fields in API tests; `Phase3StaticAccessibilityTests.test_07_non_color_cues_freshness_limitations_and_legends`; real-browser all nine legends, all **20 rendered task rows** and the **first 60 of 300 DAG nodes** checked for state+reason+last-evidence + ACTIVE-not-liveness limitation (`accessibility.md` §4; node freshness loop slices `nodes.slice(0, 60)`); drawer freshness text is covered by Node/static cases and payload inertness, not a separate real-browser drawer freshness metric; Node `workflow-view` freshness cells/drawer/legend cases |

#### FR-018 — Visual DAG with accessible table/text alternative

| AC | Status | Evidence |
| --- | --- | --- |
| 1. Fixture renders all waves/nodes/task edges/wave dependencies with labels for id/title, status, freshness, agent, review gate | **PASS** | Node `dag model...`, `dag layout...`, `workflow-view: mounts via shell API and renders SVG DAG, indicators, current wave, synchronized tables, legends and review summaries`; fresh T-064 `workflow_view_render_300_tasks` p95 **77.341 ms** (<3000 ms) with 300 nodes / render mode full; real-browser **300 SVG task nodes** and 20 rendered task rows per page (`accessibility.md` §4); 20 waves/20 lanes come from fixture/layout and static CSS checks, not a separately recorded real-browser lane-count metric |
| 2. Current wave visually/textually distinguishable; missing/failed gates distinguishable without color alone | **PASS** | Node workflow-view rendering/indicator cases; `Phase3StaticAccessibilityTests.test_07...`; real-browser non-color cues/legends/gate summaries (`accessibility.md` §4 and §7); no separate real-browser gate-summary pixel measurement is claimed |
| 3. No-plan project shows documented empty state; node table/text alternative exposes same graph facts to assistive technology | **PASS** | Backend no-plan tests above; Node `dag model: no-plan...`, `workflow-view: loading/... no-plan empty state`; `Phase3StaticAccessibilityTests.test_02_workflow_landmarks_headings_skip_link_and_table_alternative`; real-browser visible semantic `role=grid` table, caption/scope, 20 rows/window, `aria-rowcount`, skip target `#workflow-task-table`; `accessibility.md` §4/§4.1 |
| 4. Refreshing unchanged topology preserves node positions and selection; changed statuses update in place | **PASS** | Node `dag layout: status updates preserve topology positions while topology changes alter signature`; `workflow-view: SSE refresh preserves selection, filters, positions, focus and open drawer; updates statuses in place`; backend revision stability |

#### FR-019 — Task selection and detail panel/drawer

| AC | Status | Evidence |
| --- | --- | --- |
| 1. Selecting node by mouse/keyboard opens panel matching `/tasks/{taskId}`; highlights node/dependency edges | **PASS (documented real-browser scope)** | Node `workflow-view: graph roving tabindex, Enter/Space selection, drawer details and focus containment/return at desktop and 320px`, `table roving-tabindex/Arrow/Home/End/Enter/Space navigation and synchronized selection`; `task-drawer: dialog semantics...`, `safe text-only rendering...`; real-browser keyboard walkthrough opens the drawer with **Enter on a table row** and closes with Escape (`accessibility.md` §4.1). **No real-browser Space or DAG-graph-node Enter/Space activation is claimed**; those activation paths are covered by Node cases, and the served-browser walkthrough records ready-path drawer only. |
| 2. Panel shows freshness state/reason, agent assignment, review gate/finding info, dependency navigation | **PASS** | Node task-drawer safe rendering/freshness/model/tests/files/reviews/dependency callback cases; `workflow-view: drawer loading/error/retry and unknown/stale task id structured errors preserve graph`; backend task-detail parity tests; real browser records drawer detail rendered and structured error markup is static/Node-covered (no forced network failure in served browser; see §7) |
| 3. Escape and close control return focus to originating node; accessible dialog semantics | **PASS** | Node `task-drawer: focus move-in, Tab containment, background inert and Escape/close return focus to origin`; real-browser drawer `role=dialog`, `aria-modal=true`, `aria-labelledby`/`aria-describedby`, graph `inert`+`aria-hidden`, Escape restores and returns focus to originating task row (`accessibility.md` §4.1); `Phase3StaticAccessibilityTests.test_05...`; close-control activation itself is Node/static-covered |
| 4. Unknown/stale selected task ids fall back to structured error without breaking graph | **PASS** | Node `task-drawer: unknown/stale task id hooks...`; `workflow-view: drawer loading/error/retry and unknown/stale task id structured errors preserve graph`; backend 400/404 tests |

#### FR-020 — Workflow filtering and search

| AC | Status | Evidence |
| --- | --- | --- |
| 1. Each filter and combined filters return exact subset; clearing restores complete graph | **PASS** | Node `dag filters: exact subsets, combined filters, counts and graph/table sync`; `filter-ui: filter-state chips, counts, clear/remove and empty-result messaging on 300-task fixture`; `workflow-view: filters synchronize graph/table counts, chips, clear and empty-result messaging and persist view state`; real-browser filter typing `Fixture task T-300` → rows `["T-300"]`, `1 of 300`, clear restores 20 rows/300 tasks (`accessibility.md` §4.1) |
| 2. Result counts and empty-filter messaging visible/accessible; matching/nonmatching consistent | **PASS** | Node filter-ui mounted DOM accessible labels/roles/states/chips/empty-result live messaging; workflow-view filter cases; `Phase3StaticAccessibilityTests.test_03/04`; T-064 `filter_transform_300_tasks` records alternating matched counts 150/60 and asserts distinct/positive/<300 |
| 3. Filter controls labeled, keyboard operable, visible focus; state survives SSE refreshes | **PASS** | Node `filter-ui: keyboard focus, chip/clear activation and state/focus preservation across refresh`; `workflow-view: SSE refresh preserves selection, filters...`; `workflow-view: coalesced filter input...`; `accessibility.md` §4.1; `Phase3StaticAccessibilityTests.test_03/06` |
| 4. Large-fixture filtering within documented interaction budget | **PASS (documented limitation)** | **T-064 fresh default `performance.md` (selective-query methodology, no cache-skip false pass):** `filter_transform_300_tasks` n=20 mean 1.378 / p95 **1.722 ms** / max 1.938 (<50 ms), 2 warmup calls, deterministic objective-only workload where query A `Common objective` matches **150** and query B `Unique beta objective marker` matches **60** (both <300, different; matched counts `[60,150]` observed). `filter_ui_update_300_tasks` n=20 mean 17.868 / p95 **29.293 ms** / max 30.439 (<100 ms), 2 warmup updates + 20 measured `handle.applyNowFilters` updates on one mounted view; every iteration recorded `graphRendered=true`, `tableUpdated=true`, increasing `graphRenderCount` 3→23, `tableUpdateCount` 3→23, `viewStateUpdates` 6→46; matched node counts 150 vs 60; graph DOM **514 vs 244** (max 514 ≤1200), task+wave table DOM **881 vs 779** (max 881 ≤3000), table host max 892, full view max 1,933; render mode `full`. **The previous all-300-match `fixture` query p95 4.965 ms was a cache-skipped false pass and is removed/not claimed.** Fresh T-065 Node wrapper integration run (`WORKFLOW_FILTER_INTEGRATION_PERF`) recorded `Common objective`/empty modes bestWallMs **43.165 / 40.609 / 15.884** (median 54.293 / 40.908 / 16.153, graph DOM 960/921/189, table 1,051, full view 2,324/2,285/1,554), all <100 ms; that wrapper's `totalTaskRows 299` is not the T-064 selective 150/60 benchmark. **Limitation:** the 35 benchmark frontend metrics, including full mounted filter/table update, use deterministic **Node fake DOM**, not real-browser layout/paint; the headless Chromium `perf_harness.html` run measures the shared `measure_layout.mjs` integrated render/layout path only (no real-browser filter-inclusive full-view timing is claimed). URL query reflection is persisted in view state + shareable-hash helpers because the hash router/server contract reject `?` query on workflow. |

#### FR-021 — DAG zoom, pan, fit, reset and keyboard equivalents

| AC | Status | Evidence |
| --- | --- | --- |
| 1. Zoom in/out, reset, fit, pan work with mouse and documented keyboard controls; keyboard-only reachable | **PASS** | Node `viewport: bounded zoom/pan, semantic metadata...`, `fit-to-view and reset...`, `keyboard mappings avoid browser/AT conflicts, reduced motion and accessible controls`, `wheel page-scroll prevention and pan gestures...`, `node-focus forwarding...`; `workflow-view: node-focused viewport shortcuts forward +/-/0/R/F preserving node navigation, selection, drawer and focus`; real-browser node `=`, `0`, `-` twice, `R`, `F`, `0`, `ArrowRight` and graph-region `ArrowRight` pan, focus retained (`accessibility.md` §4.1) |
| 2. Zoom bounded; graph navigable at min/max; labels available via table/detail at unreadable zoom | **PASS** | Node viewport bounds 0.25x–3x fit/reset; fresh T-064 `workflow_layout_300_nodes` p95 **4.760 ms**; `Phase3StaticAccessibilityTests.test_06`; real-browser compact/overview zoom `0.512` with 300/300 labels checked, `maxOverflow=0` (`accessibility.md` §4); visible table + drawer remain available |
| 3. Selection, detail panel and filters intact after zoom/pan/fit | **PASS** | Node `viewport: fit-to-view and reset for the 300-node layout preserve selection and filters`; `workflow-view: viewport mouse/keyboard zoom, pan, fit and reset are bounded and preserve selection/filters`; real-browser node shortcut focus/task-id preservation and focus-return checks |
| 4. Controls have accessible names/states and respect reduced motion | **PASS (reduced-motion static/Node only)** | Node viewport accessible controls/reduced-motion metadata/cases; `T-060` workflow-controls CSS reduced-motion/focus/targets; `Phase3StaticAccessibilityTests.test_06`; real-browser toolbar/controls target-size check (40 HTML controls per mode vs 23.5px tolerance; CSS 24px token static; SVG nodes min heights 42–53.8px) — reduced-motion was **not** driven in real Chromium (`accessibility.md` §8.1) |

#### FR-022 — Large-graph usability on 300-task/20-wave fixture

| AC | Status | Evidence |
| --- | --- | --- |
| 1. 300-task/20-wave fixture served within performance budget; initial graph render <3 s | **PASS (documented limitation)** | Fresh T-064 `performance.md` **35/35 pass**: `/workflow` p95 **418.241 ms** (mean 352.308, max 418.349; <500 ms), body **454,653 B** (≤1 MiB); `workflow_layout_300_nodes` p95 **4.760 ms** (<150 ms); `workflow_view_render_300_tasks` p95 **77.341 ms** (<3000 ms); `workflow_integrated_render_300_tasks` worst-mode p95 **56.626 ms** (expanded 56.626/DOM 965/warmup 0; collapsed 3.595/DOM 106/warmup 1; progressive 17.291/DOM 189/warmup 1; <3000 ms); `test_phase3_integration.Phase3ScaleIntegrationTests.test_scale_workflow_task_detail_payload_ceilings_and_parity`; Node workflow-view 300-task integrated render path (`WORKFLOW_RENDER_PERF` fresh domElements 965/integratedRenderMs 56.323). Real-browser `perf_harness.html` headless Chromium PASS (T-064: layout p95 9.0 ms, render worst 68.9 ms, DOM 965/106/189; fresh T-065: layout p95 10.3 ms, render worst 60.5 ms, DOM 965/106/189 — run-to-run variation, both PASS). **Limitations:** the 35 benchmark frontend metrics use deterministic Node fake DOM; the headless Chromium perf harness measures the shared `measure_layout.mjs` layout/integrated render path only, not full mounted-view filter/table paint. Long-objective residual: bounded 300×400-char workload 560,553 B / p95 488.906 ms (<500 ms p95, max 510.775 ms; no server-side objective cap). |
| 2. Collapse/expand, filters, selection, detail responsive/correct; DOM bounded/documented | **PASS** | Node collapse/viewport/drawer/workflow-view progressive/bounded cases (`collapse: bounded DOM/progressive budget...`, `workflow-view: collapse/expand waves and groups...`, 300-task filter update); T-064 DOM caps graph max **965** ≤1200, table **1,051** ≤3000 (table host 1,062), full view 2,551; progressive 189 DOM; selective filter-update DOM max graph 514, table 881, host 892, full view 1,933; real-browser graph DOM 965 / table host 1,062 / 20 rendered rows (`accessibility.md` §4) |
| 3. Layout completion recorded with measured timing; no unbounded recursion/exponential work | **PASS** | Fresh T-064 `workflow_layout_300_nodes` p95 4.760 ms (iterative `layoutDag`, warmup 1, n=20); `measure_layout.mjs` + `perf_harness.html` exercised headlessly; `test_performance` layout/schema checks; Node dag layout perf metadata |
| 4. Performance evidence records fixture size, command, environment, measured values; missed thresholds documented with mitigation | **PASS** | `performance.md` §Fixtures/§Environment/§Phase 3 metrics/§Misses (`35/35` pass, 0 miss, 0 unverified; no threshold relaxed; `test_performance` fail-visible miss/mitigation schema; T-064 documented `workflow_endpoint` variance and allowed honest miss with failures+mitigation); §2.3 above |

### 4.2.1 Cross-referenced W7 coverage requirements (FR-026, FR-028, US-013)

These requirements are in the W7 coverage union and are covered primarily by T-029/T-031
and Phase 2 evidence; explicit rows are provided so traceability does not omit them.

| Requirement | Status | Evidence / cross-reference |
| --- | --- | --- |
| **FR-026** secret/redaction (`ses_`/non-ses session IDs, token path/hash/value, plugin token hash, absolute paths, tracebacks/raw stderr) | **PASS** | `test_phase3_security.Phase3CanarySecurityTests.test_canary_redacted_in_workflow_task_detail_and_reviews`, `test_canary_absent_from_sse_errors_logs_and_sanitized_request_paths`, `test_phase3_backend_modules_have_no_direct_io_or_secret_access`, `test_phase3_requests_read_only_allowlisted_canonical_files`; `test_workflow_api.WorkflowCanonicalTests.test_workflow_node_objective_canary_redaction_no_leak`, `TaskDetailTests.test_task_detail_redaction_canaries_and_raw_result_file_not_read`, `ReviewsApiTests.test_reviews_canary_redaction_and_record_field_projection`; `test_redaction.*` in full suite; `docs/dashboard-api.md` §9; Phase 2 `phase2-acceptance.md` FR-026/redaction and security traceability; T-065 fresh Phase 3 security run 7/7 pass (command #1, 60 tests total). Residual Low: nested `history.details.session` canary is verified via direct `redaction.redact()` because Phase 3 endpoints do not currently serialize history details (endpoint-level absence indirect; documented §7.4). |
| **FR-028** API contract (documented routes/envelopes/revisions/ETag/HEAD/error/query validation/allowlist) | **PASS** | `docs/dashboard-api.md` (contract version 1); `test_phase3_routes.Phase3RegistryTests.test_final_registry_matches_complete_documented_allowlist`, `test_real_phase3_presence_auto_registration_and_t059_registry_regression`, `test_phase3_routes.Phase3HttpTests.*`; `test_phase3_integration.Phase3RouteRegistryIntegrationTests.test_final_route_allowlist_matches_contract_doc_after_real_t024_registration`, `Phase3HttpIntegrationTests.*` envelope/revision/ETag/HEAD/405/400/404; `test_workflow_api` canonical/reviews/task API tests; Phase 2 `phase2-acceptance.md` FR-028/contract traceability; T-065 fresh Phase 3 target run 60/60 pass (command #1) and full suite 491 tests (command #7). |
| **US-013** safe derived-document reader | **PASS (documented tooling limits)** | `test_accessibility_static.RealBrowserPhase3AccessibilityTests.test_02_served_keyboard_skip_shortcuts_drawer_pager` keyboard walkthrough documents without mouse (Tab to Documents tab, Enter, Tab to select document, Enter; reader heading levels h4–h6 monotonic, non-heading content label, revision + derived-authority limitation); `Phase3StaticAccessibilityTests.test_08_no_unsafe_html_sinks_in_phase3_renderers`; Node `documents: renders safe Markdown (XSS inert, no external resources), derived label, revision and accessible keyboard list`, `documents: reader heading monotonic`, `views-d: documents shell integration...`; `test_phase3_security.Phase3MaliciousPayloadSecurityTests.test_malicious_task_review_fields_remain_inert_json_text_data` + frontend sink scan; `accessibility.md` §4.1 "Documents without mouse"/§6; Phase 2 `phase2-acceptance.md` FR-008/US-013/documents evidence (documents tests in full suite). Limitations: no axe/pa11y/Firefox/human screen reader; Markdown rendering checked via shared Node/static and browser documents walkthrough; see `accessibility.md` §8. |

### 4.3 Non-functional requirements (Phase 3-relevant)

| Requirement / AC | Status | Evidence / limitation |
| --- | --- | --- |
| **NFR-001** security defense-in-depth (negative tests, security review, headers/no third-party) | **PASS / PENDING W7 GEN2 REVIEW** | `test_phase3_security` 7 tests fresh (command #1: canary redaction in workflow/task/reviews/SSE/errors/logs, malformed/traversal/cross-project/security headers/no mutation, backend static no-direct-IO/secret audit, read-only allowlisted canonical reads, malicious payload inert JSON + frontend sink scan); `test_phase3_routes`/`test_phase3_integration` no mutation/cross-project 400/404/405; `Phase3StaticAccessibilityTests.test_01`; real-browser same-origin. Full-suite Phase 2 security tests remain green (command #7). W7 gen1 security review passed with 3 Low advisories; gen2 review not yet run. |
| **NFR-002** deterministic/resilient read paths | **PASS** | `test_workflow_api` no-plan/unknown/corrupt/query-rejection; `test_phase3_routes`/`test_phase3_integration` structured 400/404/405, revision/envelope; read-only temp-tree assertions; full-suite Phase 2 store/cache/SSE lifecycle/timeout tests; no writes. |
| **NFR-003** local performance targets | **PASS (documented limitation)** | Fresh T-064 default `performance.md` 35/35 pass, 0 miss, 0 unverified (all Phase 2 + Phase 3 budgets; `/workflow` p95 418.241 ms, layout 4.760 ms, view render 77.341 ms, integrated render worst 56.626 ms, filter transform 1.722 ms, selective filter UI update p95 29.293 ms with 150/60 matched and counters/DOM, SSE propagation max 827.545 ms, polling fallback p95 68.817 ms); fresh T-065 `test_performance` quick 13 tests (skipped=3) and headless perf_harness PASS (layout 10.3 ms/render worst 60.5 ms; T-064 recorded 9.0/68.9 ms). Frontend benchmark timings are Node fake-DOM, not browser paint; perf harness covers layout/integrated render only; no miss in recorded default run; thresholds unweakened; residual `workflow_endpoint` variance (two earlier T-064 runs 525.303/530.294 ms miss before 418.241 ms pass) and long-objective residual documented. |
| **NFR-004** multi-project/scale workload | **PASS** | Large 300-task/20-wave/2000-event and 20-project fixtures (command #1/#7); indexed context no full-history scan (`LargeScaleWorkflowTests.test_workflow_scale_indexed_context_no_full_history_scan`, `Phase3ScaleIntegrationTests.test_scale_indexed_context_no_full_history_scan`); payload ceilings; bounded graph/table/collapse/progressive/filter; T-064 bounded long-objective workload (300×400 chars: 560,553 B, p95 488.906 ms) with residual no-cap limitation; in-process read-only, no second store. |
| **NFR-005** WCAG 2.2 AA accessibility | **PASS (documented limitation/gaps)** | `accessibility.md` (refreshed by T-065); fresh command #3 `test_accessibility_static` 20/20 OK (`Phase 3 real-browser 102/102` = 98 failing-capable assertions + 4 observations; harness `168/168`); command #4 Phase 2 475/0 gaps; real-browser keyboard walkthrough (skip/table skip/filters/collapse/pan/node shortcuts/table-row Enter drawer/Escape/pager/documents/aria-live), 1280x900@1 + 640x450@DPR2 emulated 200% + 320x800@1 reflow zero horizontal scroll (1024px is static CSS breakpoint only), min contrast 5.41, 40 HTML controls/mode vs 23.5px tolerance, 300 SVG nodes min heights 42–53.8px, 300/300 labels `maxOverflow=0`. **Limitations/gaps:** no axe/pa11y/Playwright; Firefox not driven; no human screen-reader; 200% emulated; headless EventSource polling fallback; drawer loading/error/retry and reduced motion not real-browser driven; DAG-node Enter/Space and project-switcher activation not real-browser driven; freshness sample all 20 rows + first 60 of 300 nodes; WCAG checklist gaps 1.4.12, 1.4.13, 2.4.11, 2.5.2; residual W6 gen2 UX/UI Low advisories (`accessibility.md` §8.2) and W7 Lows (§7.4); formal conformance not claimed. W7 gen2 UX review pending. |
| **NFR-006** small modular maintainable boundaries | **PASS (orchestration-suite regression deferred T-035)** | Phase 3 modules `workflow.py`, `routes_phase3.py` + pure frontend dag-model/dag-layout/filters/filter-state/workflow-filters/dag-render/task-drawer/viewport/collapse; static AST/sink audits (`test_phase3_security`, `Phase3StaticAccessibilityTests.test_08`); pure freshness/gates/redaction reused; fresh full dashboard suite 491 OK (488 passed, 3 skipped). Existing orchestration suite/smoke/governance verifiers not run here; no protected/orchestration files edited. |
| **NFR-007** real automated tests + evidence | **PASS** | Fresh T-065 exact commands/exit codes/summaries/environment in §1–§2: backend 60 target + 491 discovery (488 passed + 3 skipped); Node 192/192; accessibility 20 tests + 102 browser (98 assertions + 4 observations) + 168 harness; performance quick 13 tests (skipped=3) + T-064 fresh default 35/35; preflight 3/3; temp-root fixtures only; no live session/network/secret requirement. Restricted-shell plain fallback documented honestly (§2.1). |
| **NFR-008** Python stdlib + modern browser offline, no Node/npm at runtime | **PASS** | Stdlib-only Python 3.13.5; zero third-party runtime dependencies; Node only optional built-in test runner; static hosts no external URLs (Node shell/views/Phase 3 static checks; real-browser same-origin 18 resources 0 foreign in Phase 2 shell); `test_node_syntax_checks_when_available` in full suite; Phase 3 CSS/target/reflow static checks. |
| **NFR-009** minimize data exposure/privacy | **PASS** | Phase 3 canary tests (no full session IDs/token path/hash/value/plugin_token_sha256/absolute paths in workflow/task/reviews/SSE/errors/logs); static no-direct-IO/secret orientation; temp-only fixtures; no network/telemetry; only the two owned evidence files written by T-065 (plus result JSON). |
| **NFR-010** operability (start/stop, logs, health, docs) | **PARTIAL → T-035** | Server lifecycle/health/log sanitization covered by full-suite Phase 2 tests (`test_http_server`, `test_phase2_concurrency`, `test_phase2_security`) and preflight 3/3; T-065 did not add manual browser start/stop walkthrough; user-facing troubleshooting/operations docs are W8 T-033/T-034/T-035. |
| **NFR-011** professional clear UI, limitations, reflow | **PASS (documented limitation/Lows)** | `accessibility.md` §4–§8: same-origin served shell/workflow checks, tokens/legend/limitations visible; **actual browser modes** 1280x900@1, 640x450@DPR2 (emulated 200%-zoom equivalent), 320x800@1 with zero page horizontal overflow; **1024px is covered only as a static CSS breakpoint** (not a browser mode); contrast ≥5.41; 40 HTML controls/mode checked vs 23.5px tolerance + 24px CSS token static; 300 SVG nodes min heights 42–53.8px; no misleading write controls. Residual UX Lows in unowned production files documented (`accessibility.md` §8.2); empty/no-plan visual browser walkthrough not run; independent W7 gen2 UX review pending. |
| **NFR-012** governance/model lock/reviews | **PASS (reviews pending W7 gen2)** | T-065 ran under inherited immutable model lock; only owned `dashboard/evidence/phase3-acceptance.md` and `dashboard/evidence/accessibility.md` (+ result JSON) written; no model override/migration; no protected/real-state edits; Q-004 discovery left immutable (`PLANNING/discovery.json` still `PENDING_MEASUREMENT`, measurement complete in evidence); evidence records actual commands and unexecuted/rejected items honestly. W7 gen1 reviews ran (code/testing/security/UX PASS with Lows; performance FAIL Mid F-447 fixed by T-064); gen2 reviews not self-certified. |
| **NFR-013** zero third-party runtime dependencies | **PASS** | No dependency/lockfile/package.json added; stdlib Python + vanilla ES modules/SVG/CSS; Node built-in `node:test` only; static checks confirm no external URLs/dependencies. |
| **NFR-014** concurrency/atomic isolation | **PASS** | Full-suite Phase 2 atomic-snapshot/SSE-cap/shared-poller/worker-shutdown tests remain green; Phase 3 workflow/task/reviews read immutable snapshots with revision checks (`test_phase3_integration` workflow/reviews/task envelope/revision; `Phase3ScaleIntegrationTests` no full history scan); no new mutable shared state introduced. |
| **NFR-015** on-demand local, non-deployment | **PASS (docs deferred T-035)** | Additive dashboard files only; no service/daemon/DB/deployment artifacts; read-only temp-tree and real-repository write-free guards in full suite; T-065 wrote only the two owned evidence files; operations docs owned by W8 T-033/T-034/T-035. |

### 4.4 User stories US-006..US-011 and US-013

| Story / AC | Status | Evidence |
| --- | --- | --- |
| **US-006** workflow DAG with waves/tasks/dependencies/agents/gates; derived gates match orchctl and label as view | **PASS** | Backend `test_workflow_api` canonical + objective; `Phase3HttpTests`/`Phase3HttpIntegrationTests` workflow contract/envelope; `Phase3GateParityIntegrationTests` planning/execution/final parity; Node dag/workflow-view rendering, indicators, tables, legends, review summaries; real-browser DAG visual (300 SVG nodes), current wave/legends (`accessibility.md` §4); 20 waves from fixture/layout not a separately recorded browser lane metric |
| **US-007** select task, inspect full detail, navigate dependencies and review findings | **PASS (documented real-browser scope)** | Backend `TaskDetailTests` all fields/deps/freshness/reviews + `test_phase3_integration` task contract; Node `task-drawer` rendering/focus/dependency/reviews/findings and `workflow-view` selection/drawer/unknown-stale; real-browser table-row Enter opens drawer + Escape/focus return/inert (`accessibility.md` §4.1); graph-node Enter/Space and drawer loading/error/retry are Node/static-covered, not real-browser driven (§7) |
| **US-008** filter by status/freshness/wave/agent/gate/text; zoom/pan/fit/reset keyboard+mouse; large fixture responsive | **PASS (documented limitation)** | Node `dag filters...`, `filter-ui...`, `viewport...`, `collapse...`, `workflow-view` filter/viewport/collapse/300-task integrated update (fresh best/median in command #2); fresh T-064 `performance.md` filter transform 1.722 ms / selective filter UI update 29.293 ms (150/60 matched, counters 3→23 etc.) / layout 4.760 ms / view render 77.341 ms / DOM caps; real-browser keyboard shortcuts/pan/filters/zoom (`accessibility.md` §4.1). Limitation: benchmark frontend timing uses Node fake-DOM; real-browser perf harness covers layout/integrated render only; URL query reflection limited to view state + shareable helpers; 320px/200% browser checks pass; 1024px static breakpoint only. |
| **US-009** distinguish nine freshness states; IN_PROGRESS without fresh evidence never ACTIVE | **PASS (documented sample scope)** | Full-suite `test_freshness.*`; `Phase3FreshnessIntegrationTests` parity/transitions + `test_in_progress_without_session_is_unknown_never_active`; Node format/app/workflow freshness cells/drawer/legend; real-browser freshness legends + all 20 rendered rows + first 60 of 300 nodes + ACTIVE-not-liveness limitation (`accessibility.md` §4; §7); drawer freshness browser text not separately measured |
| **US-010** strictly read-only localhost-only, no full session IDs/tokens/secrets/raw state | **PASS / PENDING W7 GEN2 REVIEW** | `test_phase3_security` 7 tests fresh (canary absence workflow/task/reviews/SSE/errors/logs; malformed/traversal/cross-project; security headers; no mutation; static audit; allowlisted reads); `test_phase3_routes`/`test_phase3_integration` GET/HEAD-only, no mutation routes, read-only temp tree; Phase 2 security/readonly/canary tests in full suite; frontend no mutation controls/external URLs. W7 gen1 security review passed; gen2 review pending. |
| **US-011** keyboard/screen-reader navigation, filters, selection, zoom/pan, drawer; complete table alternative | **PASS (documented limitation/gaps)** | `accessibility.md` §4–§8; fresh command #3: 20/20 tests, **102/102** real-browser checks (98 failing-capable assertions + 4 observations; served=85 harness=17), **168/168** harness shared cases, keyboard walkthrough (skip/material, table skip, filters, collapse, pan, node shortcuts, table-row Enter drawer modal/Escape/focus return, pager, documents via Tab/Enter, aria-live), semantic table/grid with caption/scope/`aria-rowcount`/focusable skip target, 1280/640@2/320 reflow, contrast ≥5.41, 40 HTML controls/mode vs 23.5px tolerance + 300 SVG nodes 42–53.8px min heights; Node workflow-view/task-drawer/accessibility static cases. Limitations: no axe/pa11y/Firefox/human screen-reader; pager focus/aria-rowindex and other W6 Lows; real-browser drawer error/retry, DAG-node Enter/Space, project-switcher activation and reduced-motion not driven; WCAG gaps listed in `accessibility.md` §8.3. |
| **US-013** safe derived-document reader | **PASS (documented tooling limits)** | Real-browser keyboard documents walkthrough (`RealBrowserPhase3AccessibilityTests.test_02_served_keyboard_skip_shortcuts_drawer_pager`): Tab to Documents tab, Enter, Tab to document select, Enter; reader h4–h6 monotonic headings, non-heading content label, revision + derived-authority limitation (`accessibility.md` §4.1); Node `documents: renders safe Markdown (XSS inert, no external resources), derived label, revision and accessible keyboard list`, `documents: reader heading monotonic`, `views-d: documents...`; `Phase3StaticAccessibilityTests.test_08`; `test_phase3_security` malicious payload inert JSON + frontend sink scan; full-suite documents/Phase 2 tests; Phase 2 `phase2-acceptance.md` US-013. Limitations: no axe/pa11y/Firefox/human screen-reader; reader heading/derived checks were exercised in served browser; see `accessibility.md` §8. |

---

## 5. Limitation, legend, serialization and freshness checks

| Check | Evidence | Result |
| --- | --- | --- |
| ACTIVE-not-liveness limitation visible in context | Node format/app/workflow freshness/legend cases; `Phase3StaticAccessibilityTests.test_07`; real-browser all nine legends + all 20 rendered rows + first 60 of 300 DAG nodes carry ACTIVE-not-liveness limitation (`accessibility.md` §4/§4.1); backend freshness output reason/thresholds | **PASS (documented sample scope)** |
| VERIFIED-not-provider-attestation limitation visible | Node workflow/drawer/legend + Phase 2 format/views; `Phase3StaticAccessibilityTests.test_07`; real-browser limitation text present (`accessibility.md` §4); backend model-lock/health tests | **PASS** |
| Derived-authority / derived-document limitation labeled | Node workflow/table/drawer/legend + documents reader; real-browser derived/revision text in documents reader and workflow view (`accessibility.md` §4/§4.1); `test_workflow_api` authority notes; `docs/dashboard-api.md` §1.1 | **PASS** |
| Dependency-vs-serialized-writer legend / no false parallelism | Node workflow legend/serialization cases; `Phase3StaticAccessibilityTests.test_07`; real-browser legends state no proof of parallel execution and ownership-mode serialization (`accessibility.md` §4) | **PASS** |
| Status/freshness/gate/connection legends complete and non-color (text+icon+aria) | Node shell/app status legend cases; `Phase3StaticAccessibilityTests.test_07`; real-browser legends and icon/text/ARIA cues; shared legend 9 freshness + statuses/gates/context/connection (`accessibility.md` §4) | **PASS** |
| Freshness state+reason+last-evidence on graph nodes, table rows, drawer and API; ACTIVE requires fresh evidence | `Phase3FreshnessIntegrationTests`; `test_workflow_api` task detail/workflow freshness; Node workflow-view cells/drawer/ARIA; real-browser all 20 rendered rows + first 60 of 300 nodes (`accessibility.md` §4; full 300-row/node coverage is not claimed in browser; drawer freshness is Node/static-covered); full-suite `test_freshness` | **PASS (documented sample scope)** |
| IN_PROGRESS never displayed as ACTIVE without fresh evidence | `test_freshness`; `Phase3FreshnessIntegrationTests.test_in_progress_without_session_is_unknown_never_active`; Node/UI legend wording; residual shell legacy `IN_PROGRESS` wording Low noted in `accessibility.md` §8.2 | **PASS (with documented shell wording Low)** |

---

## 6. Linked evidence and inputs

- **Phase 3 performance evidence (T-064, fresh default run 35/35 pass, refreshed after T-030):**
  [`performance.md`](performance.md) — environment, fixture sizes/status distributions,
  corrected selective-query filter-update methodology (150/60 matched, update counters
  `graphRenderCount`/`tableUpdateCount`/`viewStateUpdates`, DOM per iteration, genuine
  ≥20-sample rebuild p95 29.293 ms), all 35 metrics (Phase 2 retained + Phase 3
  workflow/layout/render/filter/DOM caps/SSE), truthful per-mode warmup (expanded 0,
  collapsed 1, progressive 1), headless Chromium `perf_harness.html` PASS, long-objective
  560,553 B/p95 488.906 ms residual, misses/mitigation policy and allowed workflow_endpoint
  honest-miss allowance, Q-004 measurement-complete + discovery PENDING_MEASUREMENT
  immutable caveat, restricted-shell fallback, no-repo-write verification.
- **Phase 3 accessibility evidence (T-031 baseline, refreshed by T-065):**
  [`accessibility.md`](accessibility.md) — preflight/Q-002, harness, real-browser
  served-shell/keyboard/reflow/contrast/targets/payload checks with exact
  assertion-vs-observation counts and sample sizes, WCAG 2.2 AA checklist with honest gaps,
  real-browser walkthrough limitations (DAG-node Enter/Space, project-switcher activation,
  drawer loading/error/retry, reduced-motion), a11y harness interactive scope, leftover TAP
  diagnostic disclosure, residual W6 gen2 UX/UI Low advisories and W7 Low advisories.
- **Phase 2 acceptance evidence (retained baseline):**
  [`phase2-acceptance.md`](phase2-acceptance.md) — Phase 2 backend/UI/security/
  performance/accessibility traceability (FR-026/FR-028/US-013 cross-references), isolation
  model, Q-001..Q-006, restricted fallback.
- **Retained performance/accessibility/remediation evidence:**
  [`phase2-performance.md`](phase2-performance.md),
  [`phase2-accessibility.md`](phase2-accessibility.md),
  [`w4-remediation-verification.md`](w4-remediation-verification.md).
- **Contract:** [`docs/dashboard-api.md`](../../docs/dashboard-api.md) (§2 constants/
  budgets, §3 envelope/cache/ordering, §4 route registry, §6.11–6.13 Phase 3 endpoints,
  §9 redaction/limitations).
- **Task result inputs referenced:** `RESULTS/T-023-attempt-1-backend-engineer.json`
  (workflow/task/reviews read models), `T-024` (routes_phase3 + T-059 registry fix),
  `T-025`–`T-028` (dag-model/layout/filters/filter UI/drawer/viewport/collapse/workflow
  view), `T-060`/`T-061`/`T-062`/`T-063` (W6 gen2 bounded render/controls/objective/
  coalesced filter/integration), `T-029` (integration/security suites), `T-030`/`T-064`
  (performance; T-064 fresh corrected evidence), `T-031` (accessibility), and refresh task
  `T-065`. These results are self-reported inputs; the fresh execution evidence for this
  artifact is §2.
- **Test modules behind §2:** `dashboard/tests/test_workflow_api.py`,
  `test_phase3_routes.py`, `test_phase3_integration.py`, `test_phase3_security.py`,
  `test_accessibility_static.py`, `test_phase2_accessibility.py`,
  `test_performance.py`, `test_fixtures.py` (PreflightTests), plus
  `dashboard/tests/frontend/node/*.test.mjs`.

---

## 7. Known gaps, limitations and residual Low advisories

### 7.1 Tooling and environment limitations (Q-002)

- No axe-core, pa11y, Playwright or other automated WCAG rule engine is installed;
  none was installed; no rule-engine conformance score is claimed.
- Only preinstalled Chromium 156 headless via stdlib CDP was driven; Firefox 153.9.0esr
  was detected but not driven.
- No human screen-reader (NVDA/JAWS/VoiceOver/Orca) or sighted manual walkthrough was
  performed; announcements verified via live-region DOM/ARIA/queue behavior only.
- "200% zoom" is an emulated 640x450@DPR2 viewport/DPR pair, not physical browser zoom
  UI or OS text scaling; 320px reflow is direct viewport emulation. 1024px is a static
  CSS breakpoint only, not a browser mode.
- In the headless served-shell run, EventSource did not establish `/events`
  (connection settled to truthful polling fallback, 0 `/events` resources). Live
  EventSource connect/reconnect is covered by Python SSE tests and Node
  `sse`/`workflow-view` cases, not a live browser EventSource connection.
- Real-browser accessibility evidence is **98 failing-capable assertions + 4 unconditional
  observations** (102 total reported); observations are connection state, pager
  focus/aria-rowindex, pager last page, compact-overview label bbox. The freshness loop
  checks all **20 rendered task rows** and the **first 60 of 300 DAG nodes** (not every
  node); DAG label bounding boxes check all 300 labels per mode and compact zoom.
- Target-size real-browser checks use a **23.5px failure tolerance** (40 visible HTML
  controls per mode) while WCAG 2.5.8 requires 24 CSS px; the 24px CSS token is statically
  checked, SVG node min heights 42–53.8px are measured, and the actual minimum HTML control
  dimension is not recorded (W7 testing Low).
- Drawer loading/error/retry and forced network failure were not injected in served
  Chromium; they are covered by static/harness/Node cases, and the harness demo renders
  loading/error/ready children simultaneously inside the hidden dialog (UX Low). Real-browser
  drawer ready path from table-row Enter + Escape/focus return passed; DAG-node Enter/Space
  activation, project-switcher link activation, and reduced-motion behavior were not
  driven in Chromium (covered by Node/static cases).
- The `a11y_harness.html` interactive demo scope in Chromium is load results/168 shared
  cases, landmarks, heading/label/table/dialog/payload checks, first Tab/Enter skip link,
  and 320px/640x450@DPR2 reflow; the rest of the written walkthrough list is static markup,
  not interactive browser checks.
- Chromium is launched with `--no-sandbox` in the test harness (host resolver restricted to
  127.0.0.1, temp profile, no proxy); this reduces test-process isolation on shared/CI
  hosts (W7 security Low) and is an accepted test-harness limitation, not a production
  setting.
- Headless `perf_harness.html` in Chromium now records real-browser DOM/SVG layout and
  integrated render timing for the shared `measure_layout.mjs` path (T-064: layout p95
  9.0 ms, render worst 68.9 ms, DOM 965/106/189; fresh T-065: layout p95 10.3 ms, render
  worst 60.5 ms, DOM 965/106/189). The 35 benchmark frontend metrics (including filter
  update/table and full mounted workflow view render) remain deterministic **Node fake-DOM**
  measurements; no real-browser filter-inclusive full-view paint timing is claimed.
- WCAG checklist gaps remaining for future/manual verification (`accessibility.md`
  §8.3): 1.4.12 Text Spacing, 1.4.13 Content on Hover/Focus, 2.4.11 Focus Not Obscured,
  2.5.2 Pointer Cancellation; formal WCAG 2.2 AA conformance is not claimed.
- Leftover T-031 diagnostic `/tmp/opencode/node-test.tap` (52,292 bytes) remains outside
  the repository; T-065 did not create or claim removal of it (outside owned paths), and
  verification commands did not write repository files or bytecode.

### 7.2 Residual W6 gen2 UX/UI Low advisories (unowned production files; not fixed by T-065)

Recorded in [`accessibility.md`](accessibility.md) §8.2 (none Blocker/High/Mid; W6
gen2 review passed with Lows only):

1. DAG label wide-glyph theoretical estimate risk (real-browser 300-label
   `maxOverflow=0` at desktop/200%/320px/compact 0.512; no synthetic wide-glyph stress).
2. Selection polite live region can be rewritten on pure roving node focus.
3. Error/retry focus recovery can drop to body if the retry button disappears on
   success/failure re-render.
4. Disabled pager/viewport controls lose focus (observed last-page pager
   `active.tag="body"` when Next disables).
5. Empty/no-plan state toolbar/message/skip fallback not walked in Chromium.
6. Redundant ancestor `aria-activedescendant` with roving DOM focus and collapse
   `aria-controls` pointing at `aria-hidden` SVG ids.
7. Shell legacy `IN_PROGRESS` wording in unowned `dashboard/static/index.html`/`app.mjs`
   contradicts evidence-based freshness legend wording.
8. Production filter instruction says updates are immediate though search debounces
   (~120 ms).
9. Missing row `aria-rowindex` (`[null, null, null]` observed); `aria-rowcount` and pager
   range text partially compensate.
10. In-flight initial refresh/polling focus-restore race observed during development;
    keyboard checks wait 2.5 s for initial refresh to settle (production focus-restore
    logic outside T-032/T-031/T-065 ownership).

### 7.3 Other honest gaps / notes

- **Q-004** remains `PENDING_MEASUREMENT` in `PLANNING/discovery.json` because discovery
  is immutable/read-only and T-064/T-065 do not edit `.autonomous` planning/state.
  Measurement is complete: T-064 fresh default `performance.md` reports 35/35 pass, 0 miss,
  0 unverified (`measurement_complete: true`, `all_budgets_met: true`,
  `discovery_read_performed: false`, `discovery_file_modified: false`,
  `discovery_status_caveat`). Orchestrator/planner/final governance should reconcile Q-004
  status after review without editing discovery in this task.
- **Scale fixture objective:** checked-in `dashboard/tests/fixtures/scale-300.json` has no
  per-node `objective` (fixture outside T-061/T-062/T-063 ownership); T-061 server emits
  `node.objective`, and T-062/T-063 objective search parity is proven via canonical
  in-memory fixture augmentation (and T-064's in-memory selective objective workload). If
  final acceptance requires objective in the fixture file itself, a fixture-owning
  remediation task would be needed.
- **Long-objective residual:** `node.objective` is verbatim with no server-side cap;
  bounded 300×400-char workload measured 560,553 B / p95 488.906 ms (max 510.775 ms) —
  p95 passes but much longer objectives can exceed 1 MiB/500 ms. Keep explicit residual or
  add an owned cap in follow-up.
- **Workflow endpoint variance:** T-064 observed two earlier default runs missing
  `workflow_endpoint` p95 at 525.303 / 530.294 ms before the recorded 418.241 ms pass.
  `DefaultPerformanceEvidenceTests` allows only an explicit honest `workflow_endpoint`
  miss with failures+mitigation; all other misses/unverified metrics fail. Monitor/profile
  snapshot/redaction path if sustained.
- **URL query reflection:** hash router and server route contract reject `?` query on
  workflow routes; filter state persists in view state and shareable-hash helpers rather
  than mutating the location hash directly (`T-026` risk).
- **Restricted shell:** canonical `PYTHONDONTWRITEBYTECODE=1 python3 -B` and `python3 -B`
  forms are rejected by this shell; plain `python3 -m unittest` was used with
  `sys.dont_write_bytecode`/dashboard bytecode cleanup and verified no `__pycache__`
  under `dashboard/`/`dashboard/tests/`. The rejected prefixed commands are not claimed as
  run (§2.1). The full suite's 3 skips are intentional default-only performance evidence
  tests. Leftover `/tmp/opencode/node-test.tap` diagnostic from T-031 is acknowledged
  (§2.2 #9), outside the repository/owned paths.
- **Not run by T-065:** existing orchestration unittest suite, smoke lifecycle,
  `opencode debug agents/config`, `verify_project_state.py`, `check_governance_consistency.py`,
  standalone AST syntax shell command, default-mode `perf_bench.py`; these are W8/T-035
  or independently re-run by testing-reviewer/reviewers. T-064's fresh default report is
  cited for performance.
- **Reviews:** W7 gen1 independent reviews ran: code/testing/security/UX PASS with Low
  advisories; performance FAIL Mid F-447 (filter-update false pass) fixed by T-064 with
  selective query/matched counts/counters/genuine rebuild evidence (verified by fresh
  `test_performance` and full suite here). W7 gen2 independent reviews remain required;
  T-065 does not self-certify acceptance. Testing-reviewer independently re-checks this
  artifact's self-reported test evidence.

### 7.4 W7 gen1 Low advisories and residual notes (not fixed by T-065; evidence accuracy applied here)

- `_assert_selected` in `test_accessibility_static.py` checks matched fragments are not
  all failing and non-empty but does not assert each required fragment matched at least
  once (test-robustness Low); all named checks were present in the fresh 102-check output.
- Final-scope gate parity verifies copied `orchctl project-accept` blocked outcome but
  does not call `project-accept` for the accept outcome after blocker resolution
  (`test_phase3_integration.py`; gate-parity Low).
- Task-detail 128 KiB ceiling is asserted on canonical fixture task `T-001` (5,696 B), not
  a worst-case task with many related reviews/long fields (payload-ceiling Low).
- Nested `history.details.session` canary is verified via direct `redaction.redact()`
  rather than a Phase 3 HTTP/SSE response because Phase 3 endpoints do not serialize
  history details; no Phase-3-specific symlink request test (shared store/paths/Phase 2
  coverage) (security Low).
- Snapshot coverage now includes stable non-secret `docs/*` and `orchestration/*` paths
  after T-064; `.opencode`/`.autonomous`/secret paths remain forbidden by spy test.
- Chromium `--no-sandbox` test-harness note and 23.5px target tolerance are recorded above.
- Default-mode allowed-miss allowance for `workflow_endpoint` remains explicit and
  documented; any other miss/unverified fails.

---

## 8. Isolation, ownership and no-unexecuted-claims confirmation

- **Only owned artifacts changed by T-065:** `dashboard/evidence/phase3-acceptance.md`
  and `dashboard/evidence/accessibility.md` (plus the required result JSON
  `.autonomous/projects/20261230-phase-2-phase-3-autonomous-orche/RESULTS/T-065-attempt-1-integration-engineer.json`).
  No other repository file, test module, production source, CSS, fixture, design doc,
  existing evidence file, `.opencode/**`, `.git/**`, `orchestration/**`, `scripts/**`,
  `opencode.json`, `PLANNING/discovery.json` or `.autonomous` state/planning file was
  modified.
- **No protected/real-state changes:** all verification commands ran with the existing
  test suites against temporary fixture roots and ephemeral loopback ports; tests use
  synthetic canary tokens in temp roots and stable non-secret dashboard/docs/orchestration
  path snapshots; no real `.autonomous` project state content or real token/secret files
  were modified. No `__pycache__`/`.pyc`/`.pyo` artifacts remain under `dashboard/` or
  `dashboard/tests/` (verified by command #8).
- **No unexecuted claims:** prefixed commands rejected (§2.1) are recorded as rejected
  and not claimed as executed; T-064 default benchmark and T-064 headless perf harness are
  cited as prior evidence; fresh T-065 runs are recorded with exact times/counts; deferred
  W8 items are explicitly marked deferred to T-035. Leftover `/tmp/opencode/node-test.tap`
  is acknowledged, not recreated or claimed removed.

---

## 9. Recommendations / next actions

1. Run the independent W7 gen2 review gates (code, testing, security, performance,
   UX/UI) against the Phase 3 deliverables, T-064 refresh and these refreshed evidence
   files; testing-reviewer should independently re-run the canonical commands where its
   shell permits (prefixed no-bytecode form if available, else plain fallback + verified
   no `__pycache__`) and confirm the 60-test Phase 3 target, 192 Node, 491 discovery
   (skipped=3), 102 browser (98 assertions + 4 observations) / 168 harness accessibility,
   475/0 Phase 2 accessibility, 13-test performance quick (skipped=3) and preflight
   3-test results.
2. Orchestrator/planner/final governance: reconcile `PLANNING/discovery.json` Q-004 from
   `PENDING_MEASUREMENT` to `ANSWERED`/`PASS` referencing `dashboard/evidence/performance.md`
   and this artifact after review (T-065 cannot edit `.autonomous` planning/state;
   measurement is complete 35/35 with 0 miss/0 unverified).
3. Schedule an unowned production follow-up for the residual W6 gen2 UX/UI Low
   advisories in `accessibility.md` §8.2 and W7 Lows (pager focus/aria-rowindex,
   error/retry focus recovery, selection live-region dedupe, empty-state toolbar/message,
   ARIA active-descendant/collapse aria-controls, shell/filter wording, wide-glyph label
   guard, target 24px strictness, drawer error/retry + DAG-node/project-switcher +
   reduced-motion real-browser coverage, objective length cap, gate accept parity,
   worst-case task-detail payload, nested history endpoint coverage).
4. Before any formal WCAG 2.2 AA conformance claim, run manual screen-reader + Firefox +
   physical 200% zoom + (if approved) axe/pa11y checks outside the restricted shell.
5. Optional follow-up: extend real-browser timing to a selective filter-inclusive mounted
   full-view update (if required) and profile/reduce `workflow_endpoint` variance; retain
   the documented honest-miss behavior and long-objective residual.
6. W8/T-033–T-035: incorporate this file into final documentation/verification, run
   the existing orchestration suite, smoke lifecycle, OpenCode debug checks and strict
   governance verifiers, and complete final acceptance with the traceability matrix.
