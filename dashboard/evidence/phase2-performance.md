# Phase 2 Performance Evidence (T-022A / T-054)

Measured by the Phase 2 benchmark `dashboard/tests/phase2_perf_bench.py` on the
validated T-006 fixtures. This file is owned by the performance task; the
benchmark itself prints JSON to stdout and writes only inside temporary roots
(never evidence, state or repository source files).

- **Benchmark tool:** `dashboard/tests/phase2_perf_bench.py` (stdlib only)
- **Validation tests:** `dashboard/tests/test_phase2_performance.py` (`Phase2PerformanceBenchmarkTests` quick + `DefaultModeBenchmarkTests` default)
- **Measured report timestamp (UTC):** `2026-12-31T11:57:07+00:00`
- **Mode:** default (`quick_mode: false`; 20 measured HTTP samples + 3 warmup; 20 samples per Markdown pattern, activity iteration, agent/document view and SSE polling fallback; 20 view iterations + 2 warmup; 5 real SSE mutations x 4 subscribers = 20 propagation samples)
- **Total benchmark runtime:** 28,026.376 ms (28.03 s)
- **Summary:** 27 metrics: **27 pass, 0 miss, 0 unverified**.
- **Bounded agents view:** initial render has at most **653 DOM nodes** (documented `AGENTS_INITIAL_DOM_NODE_CAP = 3000`), 29 collapsed native `<details>/<summary>` disclosures, **0 initial task-usage cards**, and 11 bounded per-agent freshness samples; all 300 profile + 289 assigned task surfaces are preserved in the model and rendered lazily on expansion.

## Environment

| Item | Value |
| --- | --- |
| Platform | Linux 6.12.116+deb13-amd64, x86_64, 4 CPUs |
| Python | CPython 3.13.5 (stdlib-only runtime) |
| Node.js | v24.24.0 (`node`, major 24, built-in test runner available) |
| Browser probe | `chromium`, `firefox`, `firefox-esr` found by preflight |
| A11y probe | none found (`found: []`) |
| Preflight Q-001 | ANSWERED: Node >= 20 available for pure-logic Node tests |
| Preflight Q-002 | ANSWERED: not all browser/a11y tools present; no installs performed; frontend timings use Node fake DOM, not real browser layout/paint |
| Preflight Q-004 | PENDING_MEASUREMENT: fixtures measured here; W7 reassessment reruns |
| Temp root base | isolated temp base `/tmp/phase2-perf-default-xbh4gn8d` (benchmark sub-roots created and removed; sentinel snapshot unchanged) |

## Fixtures

Fixtures were built with `dashboard.tests.fixtures` (T-006) inside temporary
roots and validated with the copied real `orchestration/orchctl.py validate`
(no real repository `.autonomous`/token paths were read or modified by the
benchmark or performance tests).

| Fixture | Projects | Tasks | Waves | Events | Reviews | Total state bytes | Max state bytes | Build ms | Copied orchctl validate |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 20-project (includes scale-300-project) | 20 | 395 | 39 | 2513 | 217 | 2,332,040 | 1,563,604 | 1704.372 | exit 0, `ok:true`, 259.940 ms |
| Large (scale-300-project only) | 1 | 300 | 20 | 2000 | 65 | 1,563,604 | 1,563,604 | 207.396 | exit 0, `ok:true`, 262.056 ms |

Large project (`scale-300-project`) state is 1,563,604 bytes with 300 tasks, 20
waves, 2000 history events and 65 reviews in both roots.

### Task status distribution

| Fixture | COMPLETED | IN_PROGRESS | PENDING | FAILED | BLOCKED |
| --- | ---: | ---: | ---: | ---: | ---: |
| 20-project aggregate (395 tasks) | 305 | 20 | 30 | 20 | 20 |
| Large fixture (300 tasks) | 286 | 1 | 11 | 1 | 1 |

### Wave status distribution

| Fixture | ACCEPTED | IN_PROGRESS |
| --- | ---: | ---: |
| 20-project aggregate (39 waves) | 19 | 20 |
| Large fixture (20 waves) | 19 | 1 |

Live frontend payload sizes from the 300-task fixture: `/agents` 284,056 bytes;
`/documents` list 64,945 bytes (317 documents); selected document
`TASKS/T-001.md` 1,427 bytes.

## Methodology

- **HTTP timing:** `time.perf_counter` around loopback `http.client` request +
  full response body read; client-side JSON validation excluded from latency.
- **Samples:** 3 warmup requests per HTTP endpoint, then 20 measured requests
  across 2 concurrent clients (`concurrency_clients: 2`). Every response status,
  envelope shape and relevant payload fields were validated; exact canonical
  body bytes were recorded.
- **Percentiles:** nearest-rank, index `ceil(p/100*n)-1`; tables show `n`,
  `mean`, `p95`, `max` and bytes as applicable.
- **Project health:** cold request after `adapter.clear_cache()`;
  `CountingRunner` wraps the real subprocess runner and records spawn delta and
  max concurrently active engine subprocesses. Warm requests use a fixed clock
  inside the 10 s TTL cache. Debounce probe temporarily shortens only the
  adapter's in-memory TTL to 1.0 s, advances the injected fixed clock by 2.0 s
  (past TTL, inside the 5.0 s debounce window) and restores it.
- **SSE:** real loopback streams to `/api/projects/scale-300-project/events`;
  4 subscribers; 1.0 s shared poll interval; idle observation window 2.2 s; 5
  real copied-`orchctl` `failure-add` mutations (20 subscriber delivery
  samples). Propagation is measured from `orchctl` completion to each
  subscriber's `state_changed` frame.
- **Frontend/Node:** temporary Node harness (kept only in the temp root in
  deterministic fake DOM; no browser layout/paint). It imports the actual
  `dashboard/static/js` modules (`markdown.mjs`, `views/activity.mjs`,
  `views/agents.mjs`, `views/documents.mjs`, `sse-client.mjs`). Markdown uses
  `renderMarkdown` (parse + HTML render) on adversarial `_word`, `*a` and
  distinct-backtick inputs with 1 warmup + 20 samples per pattern (n=60
  aggregate per size); activity uses real `mount` + 10x `loadMore` +
  SSE-style `refresh` over 2000 events for 20 iterations; agents/documents use
  actual live API payloads from the 300-task fixture for 2 warmups + 20
  measured iterations; polling fallback uses
  `createSseClient({EventSource:null, pollIntervalMs: DEFAULT_POLL_INTERVAL_MS})`
  against the live loopback server for 20 samples.
- **Agents view bounded rendering:** `dashboard/static/js/views/agents.mjs`
  renders the 29-agent catalog table and one collapsed native
  `<details>/<summary>` disclosure per agent; task usage/freshness/override/
  review bodies are created on the first open/toggle and cached. Initial DOM
  node cap is exported as `AGENTS_INITIAL_DOM_NODE_CAP = 3000`; the measured
  maximum was 653 nodes. Full model data (300 profile task surfaces + 289
  assigned task surfaces) remains available on expansion.
- **SSE polling fallback interval:** the harness passes the actual
  `DEFAULT_POLL_INTERVAL_MS` value (2,000 ms) to `createSseClient` as
  `pollIntervalMs`; the report records `configured_poll_interval_ms: 2000`,
  `default_poll_interval_ms: 2000` and `harness_poll_interval_ms: 2000`. This
  corrects the prior evidence mismatch where the harness requested 500 ms while
  reporting the 2,000 ms default.

## HTTP endpoint budgets (20-project + large validated fixtures)

| Metric id / endpoint | Threshold | n | Mean ms | p95 ms | Max ms | Body bytes (mean / max / budget) | Status |
| --- | --- | ---: | ---: | ---: | ---: | --- | --- |
| `projects_list` — `GET /api/projects` (20 projects) | p95 < 250 ms | 20 | 136.707 | 158.446 | 159.081 | 24,350 / 24,350 / — | **PASS** |
| `project_detail` — `GET /api/projects/scale-300-project` | p95 < 300 ms | 20 | 60.487 | 70.373 | 78.744 | 2,305 / 2,305 / — | **PASS** |
| `activity_limit_100` — `GET .../activity?limit=100` | p95 < 150 ms; body <= 256 KiB | 20 | 56.154 | 60.922 | 73.597 | 19,479 / 19,479 / 262,144 | **PASS** |
| `activity_limit_500` — `GET .../activity?limit=500` | p95 < 300 ms; body <= 512 KiB | 20 | 115.503 | 125.706 | 126.732 | 107,040 / 107,040 / 524,288 | **PASS** |
| `health_endpoint_20_projects` — `GET /api/health` (20 projects) | p95 < 50 ms | 20 | 1.545 | 1.968 | 2.274 | 234 / 234 / — | **PASS** |
| `health_endpoint_large_fixture` — `GET /api/health` (large) | p95 < 50 ms | 20 | 1.284 | 1.596 | 1.676 | 233 / 233 / — | **PASS** |

All HTTP responses were status 200; activity responses returned exactly 100 /
500 events from `total_history: 2000` in newest-first order. The project detail
measurement's adapter status cache was warmed by warmup (warmup spawn delta 1);
measured requests had no further spawns.

### `/api/health` no eager state.json content reads

Instrumented GET `/api/health` requests patched
`store.safe_read_bytes`, `store.load_snapshot`, `store.build_index` and
`store.list_projects` with counting wrappers:

| Fixture | Response project_count | Expected | `safe_read_bytes` | `load_snapshot` | `build_index` | `list_projects` | No eager state reads |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 20 projects | 20 | 20 | 0 | 0 | 0 | 0 | **PASS** |
| Large fixture | 1 | 1 | 0 | 0 | 0 | 0 | **PASS** |

## Project health cache, spawn counts, semaphore and debounce

Real copied `orchctl.py` subprocesses via `CountingRunner`; spawn counts are
deltas around each probe. Semaphore max is `2`, debounce is `5.0 s`, cache TTL
is `10.0 s`, combined deadline `3.0 s`.

| Metric id / probe | n | Mean ms | p95 ms | Max ms | Spawn delta | Cache status | Semaphore/debounce | Status |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- | --- |
| `project_health_cold_20_projects` (20 projects cold miss) | 1 | 707.885 | 707.885 | 707.885 | 3 | miss | max 2 / 5.0 s | **PASS** |
| `project_health_warm_20_projects` (20 projects warm hit) | 20 | 45.922 | 47.270 | 47.624 | 0 | hit (all) | max 2 / 5.0 s | **PASS** |
| `project_health_debounce_probe_20_projects` | 1 | 44.138 | 44.138 | 44.138 | 0 | debounced | max 2 / 5.0 s | **PASS** |
| `project_health_cold_large_fixture` (large cold miss) | 1 | 695.840 | 695.840 | 695.840 | 3 | miss | max 2 / 5.0 s | **PASS** |
| `project_health_warm_large_fixture` (large warm hit) | 20 | 45.267 | 47.472 | 52.234 | 0 | hit (all) | max 2 / 5.0 s | **PASS** |
| `project_health_debounce_probe_large_fixture` | 1 | 44.402 | 44.402 | 44.402 | 0 | debounced | max 2 / 5.0 s | **PASS** |
| `health_semaphore_probe_20_projects` (`project-01` + `project-02`) | 2 | 389.446 | 389.639 | 389.639 | 6 | miss (both cold) | observed max active **2** / cap 2 | **PASS** |

Cold request latency includes three real `orchctl` subprocess calls
(`validate`, `recover`, `status`); warm hits served from the TTL cache with zero
spawns. The debounce probe confirms that a TTL-expired request inside the 5.0 s
debounce window is served as `debounced` with zero spawns.

## Static assets and JSON ETag serving overhead

| Metric id / request | Threshold | n | Mean ms | p95 ms | Max ms | Body bytes max | Status |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| `static_asset_200` — `GET /static/js/app.mjs` (67,267-byte asset) | p95 < 250 ms | 20 | 1.423 | 1.648 | 1.670 | 67,267 | **PASS** |
| `static_asset_304` — same with matching `If-None-Match` | p95 < 250 ms | 20 | 1.466 | 1.634 | 1.836 | 0 | **PASS** |
| `json_etag_304` — `GET /api/projects` with matching `If-None-Match` | p95 < 250 ms | 20 | 135.042 | 150.355 | 150.509 | 0 | **PASS** |

Static responses carried `Cache-Control: public, max-age=60` and matching
strong ETags; JSON 304s carried `Cache-Control: no-store` and empty bodies. The
JSON ETag 304 path rebuilds and hashes the canonical `/api/projects` body, as
required by the contract; measured overhead remains within 250 ms (accepted
local-scale cost recorded as a limitation).

## SSE propagation, shared poller fan-out and polling fallback

| Metric id / check | Threshold / check | n | Mean ms | p95 ms | Max ms | Status |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| `sse_shared_poller_reads` (metadata reads; structural) | 1 poller/4 subscribers; shared reads | 3 | 49.671 | 55.405 | 55.405 | **PASS** |
| `sse_state_change_propagation` (4 subscribers, 5 real mutations) | max delivery < 2000 ms | 20 | 801.621 | 836.919 | 836.940 | **PASS** |
| `sse_polling_fallback_refresh` (Node `createSseClient` fallback) | p95 < 250 ms | 20 | 68.204 | 70.663 | 108.804 | **PASS** |

Shared poller observations with 4 subscribers on `scale-300-project`:

- Initial shared metadata reads: **1** for 4 subscribers (not 4).
- Shared poller threads: **1**.
- Idle observation window: 2.20 s at 1.0 s poll interval; reads during window:
  **2** (expected maximum `int(elapsed/interval)+2 = 4`); read errors: 0.
- Per-mutation `poll_reads_during_mutation`: **1** each; changed domains
  `["failures", "history", "project"]`; history length 2001..2005; all 4
  subscribers received matching revision and sequence for each mutation.
  Per-mutation max delivery: 707.850 ms, 812.767 ms, 832.363 ms, 818.390 ms,
  836.940 ms (mutation durations 209.313-221.080 ms). Poller read latency over
  the full run: n=8, mean 52.631 ms, p95 61.358 ms.
- After all streams closed, poller/connection cleanup succeeded
  (`cleanup_ok: true`).
- Polling fallback details: `poll_path: /api/projects`, `revision_found: true`,
  `configured_poll_interval_ms: 2000`, `harness_poll_interval_ms: 2000`,
  `default_poll_interval_ms: 2000`, `poll_interval_option: pollIntervalMs`.

## Frontend render and Markdown measurements (Node 24.24.0 harness)

| Metric id | Threshold | n | Mean ms | p95 ms | Max ms | Details | Status |
| --- | --- | ---: | ---: | ---: | ---: | --- | --- |
| `markdown_adversarial_64k` | p95 < 50 ms | 60 | 4.250 | 6.934 | 8.703 | max pattern p95 7.691 (`underscore` 5.330, `star` 7.691, `backticks` 4.498; 20 samples each); outputs 65,543 chars | **PASS** |
| `markdown_adversarial_near_1m` | p95 < 500 ms | 60 | 69.726 | 106.609 | 111.704 | max pattern p95 107.538 (`underscore` 82.600, `star` 107.538, `backticks` 40.670; 20 samples each); outputs 1,048,007 chars | **PASS** |
| `activity_view_initial_render` | p95 < 250 ms | 20 | 10.524 | 18.668 | 22.191 | real `activity.mount`; 100 events initial | **PASS** |
| `activity_view_refresh` | p95 < 100 ms | 20 | 1.959 | 2.523 | 3.527 | incremental refresh after 2000-event multi-page load | **PASS** |
| `activity_view_load_more` | p95 < 100 ms | 200 | 2.267 | 6.124 | 22.506 | pages 2-11 across 20 iterations | **PASS** |
| `activity_view_caps` | retained <= 1000; rendered/DOM event nodes <= 200 | 20 iterations | — | — | — | observed max retained **1000**, max rendered **200**, max DOM event nodes **200**; `fullRenders` incremental | **PASS** |
| `agents_view_render_300_tasks` | p95 < 200 ms | 20 | 14.928 | 23.115 | 23.433 | 29 agents, 300 profile + 289 assigned task surfaces in model; initial DOM max **653** nodes (cap `AGENTS_INITIAL_DOM_NODE_CAP` **3000**), 29 collapsed disclosures, 0 initial usage cards, 11 freshness samples; 284,056-byte payload; 2 warmups | **PASS** |
| `documents_view_render_300_tasks` | p95 < 200 ms | 20 | 10.110 | 21.352 | 21.713 | 317 documents; 64,945-byte list + 1,427-byte `TASKS/T-001.md` | **PASS** |
| `sse_polling_fallback_refresh` | p95 < 250 ms | 20 | 68.204 | 70.663 | 108.804 | Node `createSseClient({EventSource:null, pollIntervalMs: DEFAULT_POLL_INTERVAL_MS})` `pollNow()` against live `/api/projects`; 2,000 ms configured poll interval matches harness option; revision found | **PASS** |

### Misses, mitigation and honest reporting

- **Misses:** none. All 27 metrics passed in this default-mode run
  (`metrics_passed: 27`, `metrics_missed: 0`, `metrics_unverified: 0`). The
  previous `agents_view_render_300_tasks` miss (p95 237.062 ms, 24,918 DOM
  nodes, n=20) is resolved by bounded lazy disclosures to **p95 23.115 ms** and
  **653 max initial DOM nodes**; no threshold was weakened and no pass is
  claimed for any unverified metric.
- **Mitigation policy retained:** if a future run misses a budget, the metric
  reports `status: miss`, `passed: false`, concrete `failures` and a
  `mitigation`; `test_phase2_performance.py` rejects silent passes and requires
  failure+mitigation fields.
- **Node/browser limitation (Q-002):** Node 24.24.0 is available and all Node
  metrics ran; however frontend timings use the deterministic Node fake DOM,
  not a real browser layout/paint measurement. Headless browser binaries were
  detected but not driven for this benchmark; a11y tooling was absent. No
  browser-layout pass is claimed.
- **Accepted cost notes:** JSON ETag 304 path rebuilds/hashes the canonical
  `/api/projects` body (p95 150.355 ms, within 250 ms); SSE shared poller
  metadata read on the 300-task fixture costs mean 49.671 ms / p95 55.405 ms per
  1.0 s poll (informational; shared across subscribers).

## Exact commands, shell fallback and no-repo-write verification

Canonical env-prefixed commands were attempted in this restricted shell and
were **rejected by the shell permission policy** (`permission.rejected` /
`Permission denied: shell`); they were not claimed as run:

```text
PYTHONDONTWRITEBYTECODE=1 python3 -B dashboard/tests/phase2_perf_bench.py --json                     # rejected
PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest dashboard.tests.test_phase2_performance -v        # rejected
PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s dashboard/tests -t . -v               # rejected
```

The default-mode measurements above were produced by the allowed restricted-shell
form:

```text
python3 -m unittest dashboard.tests.test_phase2_performance.DefaultModeBenchmarkTests.test_default_report_mode_samples_and_metric_completeness -v
```

That test launches the benchmark as a subprocess with `PYTHONDONTWRITEBYTECODE=1`
in its environment and argv
`[sys.executable, "-B", dashboard/tests/phase2_perf_bench.py, --json, --temp-base, <isolated temp dir>]`
(report `invoked_argv` recorded `--json --temp-base /tmp/phase2-perf-default-xbh4gn8d`).
The committed default validation path (all default-mode assertions) is:

```text
python3 -m unittest dashboard.tests.test_phase2_performance.DefaultModeBenchmarkTests -v
```

Plain allowed commands used from the repository root:

```text
python3 -m unittest dashboard.tests.test_phase2_performance -v
python3 -m unittest discover -s dashboard/tests -t . -v
node --test dashboard/tests/frontend/node/views-b.test.mjs
```

No repository files, evidence files, state files, token/secret paths or
bytecode were written by the benchmark runs. `test_phase2_performance.py`
now snapshots only stable non-secret dashboard source/config/fixture/evidence
paths plus an isolated temp-root sentinel, compares pre/post snapshots and
bytecode listings, and has a spy test asserting that the snapshot helper never
opens/stats `.opencode` or `.autonomous` or token/secret paths; it no longer
walks or hashes the real repository. No `__pycache__` artifacts were left by
the test/suite runs (restricted plain-command fallback cleanup verified).

## Retained budgets / traceability

- `FR-006`, `FR-008`, `FR-015`, `NFR-002`, `NFR-003`, `NFR-004`, `NFR-005`,
  `NFR-007`, `US-003` covered by T-054 with T-022A evidence retention.
- All budgets sourced from `dashboard/config.py` where defined
  (`PROJECTS_P95_BUDGET_MS=250`, `PROJECT_DETAIL_P95_BUDGET_MS=300`,
  `ACTIVITY_P95_BUDGET_MS={100:150,500:300}`,
  `ACTIVITY_BODY_BUDGET_BYTES={100:262144,500:524288}`,
  `SSE_CHANGE_PROPAGATION_BUDGET_MS=2000`) plus T-022A concrete thresholds
  (`/api/health` p95 < 50 ms, Markdown 64 KiB < 50 ms, near-1 MiB < 500 ms,
  static/JSON ETag < 250 ms, activity initial < 250 ms, refresh/load-more
  < 100 ms, retained <= 1000, rendered/DOM <= 200, agents/documents render
  < 200 ms, SSE polling fallback < 250 ms).
- Report JSON contains per-metric `status`, `passed`, `threshold_ms`,
  `evaluated_value_ms`, `methodology`, `failures`, `mitigation`, `n`, mean/p95/max,
  payload bytes, statuses, concurrency and environment; `test_phase2_performance.py`
  validates schema, coverage, payload ceilings, no eager health state reads,
  caps, bounded lazy agents DOM, >=20 default samples, polling interval/config
  consistency, fail-visible miss mitigation and secret-free repository/temp-root
  snapshot safety.
