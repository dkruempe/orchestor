# Phase 2 + Phase 3 Accessibility Evidence (T-031, refreshed by T-065)

- **Project:** `20261230-phase-2-phase-3-autonomous-orche`
- **Task:** T-031 — full accessibility harness, static/escaping checks, keyboard/reflow
  evidence and WCAG 2.2 AA checklist; refreshed by T-065 for evidence accuracy/counts/
  command reconciliation/honest limitations
- **Date:** 2026-12-31
- **Owner:** `ux-ui-engineer` (T-031); refreshed by `integration-engineer` (T-065)
- **Owned artifacts:**
  - T-031: `dashboard/tests/frontend/a11y_harness.html`,
    `dashboard/tests/test_accessibility_static.py`,
    `dashboard/evidence/accessibility.md` (this file)
  - T-065 edits only `dashboard/evidence/accessibility.md` (+ required result JSON);
    harness and test module were treated read-only and re-verified.
- **Overall classification:** **VERIFIED — implementation evidence passes with documented
  tooling limitations and residual Low advisories.** T-031 recorded 20/20 new
  accessibility tests, **487 passed / 3 skipped of 490** discovered Python tests, Node
  wrapper tests **192** (typo `192/model` corrected), 102/102 reported real-browser checks,
  and 168/168 shared harness cases; T-065 fresh runs record 20/20 accessibility tests,
  **488 passed / 3 skipped of 491** full discovery, **192/192** Node wrappers, **102**
  real-browser results (**98 failing-capable assertions + 4 unconditional observations**,
  served=85 harness=17), **168/168** harness shared cases, and Phase 2 accessibility
  **475 passed / 0 failed / 0 gaps / 0 skipped**. This is **not** a formal WCAG conformance
  certification: no axe/pa11y/Playwright scanner was available, Firefox was not driven,
  and no human screen-reader session was performed (Q-002). Residual non-blocking W6 Low
  advisories remain in production files outside this task's owned paths and are listed
  honestly in §8. Q-004 measurement is complete via T-064 `performance.md` (35/35 budgets,
  0 miss/0 unverified) while `PLANNING/discovery.json` Q-004 remains
  `PENDING_MEASUREMENT` because discovery is immutable/read-only and not edited here.

Requirements covered: NFR-005, NFR-007, NFR-011, NFR-012, US-011, US-013, FR-011, FR-019,
FR-021, FR-026 (cross-reference), FR-028 (cross-reference), NFR-003/NFR-004 (performance
cross-reference); Phase 2 regression confirmation against T-022B/T-058.

---

## 1. Environment and preflight tool status (Q-002)

The read-only preflight facts are collected by `dashboard/tests/preflight.py` through
`collect_preflight()` and re-observed by the Phase 2 accessibility tests in this run (the
direct CLI is rejected by the restricted shell; see §3):

| Tool / capability | Observed result |
| --- | --- |
| Python | 3.13.5 (Linux 6.12.116+deb13-amd64, x86_64) |
| Node.js | v24.24.0 (`node:test` available; Q-001 answered) |
| Preinstalled browsers | Chromium 156.0.8078.159 (driven headless via loopback CDP), Firefox 153.9.0esr (detected, **not driven**) |
| Accessibility scanners | none: `axe` and `pa11y` binaries absent; Python `playwright` / `axe_selenium_python` absent |
| Network / installs / writes | `network_used=false`, `installs_performed=false`, `writes_performed=false`, `read_only=true`; no packages installed |
| Restricted harness | `dashboard/tests/frontend/run_browser_harness.py` serves loopback-only GET/HEAD allowlisted `/frontend/` assets including `a11y_harness.html` and `testkit.mjs` |

**Q-002 status:** **ANSWERED — partial tool availability.** Chromium and Firefox are
preinstalled, but no automated accessibility rule scanner is available. Nothing was
installed. The real-browser evidence therefore uses the preinstalled Chromium binary over
a temporary isolated loopback dashboard server and the Chrome DevTools Protocol (CDP)
driven by stdlib Python, combined with static source/CSS checks, the shared Node test
cases, and the checklist in §7. No axe/pa11y rule scan, Firefox run, real browser zoom UI
action, or human screen-reader pass is claimed. Chromium is launched with `--no-sandbox`
in the test harness (host resolver restricted to 127.0.0.1, temporary profile, no proxy);
this reduces test-process isolation on shared/CI hosts (W7 security Low) and is an
accepted test-harness limitation, not a production setting.

**Q-004 context:** performance measurement is complete in T-064
`dashboard/evidence/performance.md` (fresh default report timestamp
`2026-12-31T20:05:47+00:00`, 35/35 metrics pass, 0 miss, 0 unverified; `measurement_complete:
true`, `all_budgets_met: true`). `PLANNING/discovery.json` Q-004 remains
`PENDING_MEASUREMENT` because discovery is immutable/read-only and T-064/T-065 do not edit
`.autonomous`; `perf_bench` reports `discovery_read_performed: false`,
`discovery_file_modified: false` and the immutable caveat. Final governance/acceptance
should reconcile Q-004 after review without editing discovery in these tasks.

---

## 2. What was delivered

### 2.1 `dashboard/tests/frontend/a11y_harness.html`

Self-contained browser accessibility harness served through the restricted loopback allowlist:

- Loads the **real production CSS** files: `base.css`, `layout.css`, `components.css`,
  `views-a.css`, `views-b.css`, `views-c.css`, `filters.css`, `workflow.css`,
  `workflow-controls.css`.
- Loads exactly one external module script, `/frontend/testkit.mjs`, with
  `data-testkit-boot="browser-harness"`; there is **no inline script, inline style,
  event-handler attribute, external URL or external resource** in the document.
- Runs the shared frontend testkit case suite in the real browser (fixture data, real JS
  modules) and shows live `PASS`/`FAIL` totals and per-case results in a polite status
  region (`#harness-status`, `#harness-summary`, `#harness-total`, `#harness-passed`,
  `#harness-failed`, `#harness-results`).
- Renders a real-CSS keyboard walkthrough demo: skip link and labelled landmarks
  (`banner` header, project switcher and project view tabs, `main#main-content
  tabindex="-1"`, footer); workflow view with labelled sections, filter search/select
  controls, graph region and keyboard-focusable task node, viewport toolbar and collapse
  controls, visible semantic task table/grid with caption/scope/row focus and focusable
  skip target, native drawer dialog markup with loading (`role=status`), error
  (`role=alert`) and Retry states, document reader region, freshness/dependency/
  serialization/limitation legends, and an escaped malicious-payload sample rendered only
  as inert text.
- **Interactive scope note:** the harness demo's loading/error/ready children are all
  present simultaneously inside the hidden dialog (UX Low; a manual reviewer unhiding it
  should be aware); in Chromium, only the results/counters, DOM structure checks, first
  Tab/Enter skip link, and 320px/640x450@2 reflow are interactively driven. The rest of the
  written walkthrough list is static markup, not interactive browser behavior.
- Documents the keyboard sequence and 320px/200% reflow expectations inline without
  script/style attributes.
- Open in the browser with the documented route hash `#/projects/mem/overview` so the
  shared router case has a deterministic hash route; the harness intentionally omits
  `id="app-shell"` so the production app shell does not auto-boot against `/api/projects`.

### 2.2 `dashboard/tests/test_accessibility_static.py`

Stdlib-only unittest module discovered by `python3 -m unittest discover -s dashboard/tests -t .`;
writes no repository files (temporary fixtures/servers only), sets
`sys.dont_write_bytecode = True`, and reuses the existing process-scoped bytecode cleanup
and restricted child environment from `phase2_accessibility_checks`:

- **`Phase2AccessibilityConfirmationTests` (3 tests):** re-runs the Phase 2 static
  accessibility check functions; confirms Phase 2 evidence/checks/modules exist, still
  report 475 passed / 0 gaps, and record the Q-002 limitations (`axe`, `pa11y`,
  `Playwright`, `Firefox`, human screen-reader) and the T-055 `.view-link` target-size fix
  without TODO/TBD markers.
- **`Phase3StaticAccessibilityTests` (13 tests):**
  - assets present for Phase 3 workflow/DAG/drawer/filters/viewport/collapse JS, views,
    CSS, Node wrappers, shared cases, harness and evidence;
  - no inline script/style/handlers, no external URL/fetch/CSS import/url()/font-face, no
    storage/cookie/mutating methods/mutation API paths in Phase 3 renderers, no unexpected
    form controls;
  - workflow landmarks, heading outline, labelled regions/sections, labelled
    filter/button/drawer/viewport/collapse controls, `type="button"`, visible semantic
    table/grid alternative with caption, column/row headers, `aria-rowcount`, skip link
    `#workflow-task-table` and focusable `tabindex="-1"` skip target, no `display:none`
    table hiding;
  - `aria-live` polite/atomic/visually-hidden regions, initial empty/suppressed state,
    coalescing/throttling/dedupe contracts in shell/state/filter/workflow/drawer/viewport,
    error-only assertive alert;
  - drawer dialog contract (`role=dialog`, `aria-modal=true`, `aria-labelledby`,
    `aria-describedby`, initial focus, background inert/aria-hidden, focus trap, Escape,
    focus return, loading/error/retry tokens) and no positive `tabindex`;
  - CSS `:focus-visible` 3px solid `--color-focus` + offset in all Phase 3 CSS,
    `prefers-reduced-motion` no-preference guards and motion-killing reductions,
    `--target-min: 24px` and >=24px rules for every interactive selector, no flex
    overrides on table cells, 320/480/768 breakpoints, `min-width:0`,
    `overflow-wrap:anywhere`, internal scrolling and no 320px content hiding;
  - non-color cues (icons + text + ARIA labels), nine freshness states,
    ACTIVE-not-liveness / IN_PROGRESS-never-implies-ACTIVE /
    VERIFIED-not-provider-attestation / derived-authority limitation text, state + reason
    + last-evidence surfaces on table cells, graph node ARIA labels, drawer freshness block,
    serialization/dependency/no-false-parallelism legends;
  - no unsafe HTML sinks (`innerHTML`, `outerHTML`, `insertAdjacentHTML`,
    `insertAdjacentText`, `document.write`/`writeln`, `new Function`, `eval(`, `srcdoc`,
    `setAttribute("style")`, unsafe element creation) in any Phase 3 renderer; safe DOM
    primitives, blocked tags/attributes, URL validation, attribute text neutralizers;
    review/finding and drawer detail segments have no anchors/hrefs/`raw: true`;
  - explicit FR-011 payload classes for task-detail drawer and review/finding surfaces,
    executed against the real renderer modules through the shared cases (workflow malicious
    state fields, drawer safe text-only rendering, drawer malformed ids);
  - full Phase 3 Node wrapper suite executed via `node --test` with counts parsed and
    asserted (`fail == 0`, `tests >= 192`, `pass == tests`, `skipped == 0`);
  - harness structure/accessibility/payload static checks and restricted-harness
    conventions.
- **`RealBrowserPhase3AccessibilityTests` (4 tests):**
  - `test_01_served_workflow_structure_reflow_targets_contrast_limits` — served-shell
    workflow structure/reflow/targets/contrast/limits at desktop **1280x900@1**,
    **200%-zoom-equivalent 640x450@2**, and **320px reflow 320x800@1**, using a temporary
    `build_large_root` fixture (`scale-300-project`, 300 tasks); **1024px is only a static
    CSS breakpoint, not a browser mode**;
  - `test_02_served_keyboard_skip_shortcuts_drawer_pager` — served-shell keyboard
    walkthrough (skip link, in-view skip table link, filters, collapse/expand, graph-region
    pan, node `+ = - _ 0 R F` shortcuts, **table-row Enter** drawer modal/inert/Escape/focus
    return, pager, aria-live refresh, documents via Tab/Enter without mouse); **no DAG-node
    Enter/Space, project-switcher Enter activation, or drawer loading/error/retry failure
    injection** in this browser test;
  - `test_03_served_payload_inertness_real_dom` — served-shell FR-011 malicious payload
    rendering in a real Chromium DOM via `workflow.mount` with
    drawer/review/finding/state fields;
  - `test_04_a11y_harness_real_browser` — `a11y_harness.html` served through the
    restricted allowlist and exercised in real Chromium (168 shared cases, harness DOM
    checks, first Tab/Enter skip link, 320px and 640x450@2 reflow).
  - If Chromium is absent the real-browser class skips and records that tooling limitation
    instead of claiming a pass.

**Real-browser result accounting (fresh T-065):** `102 passed, 0 failed, 102 total;
served=85 harness=17`. These 102 entries are **98 failing-capable assertions + 4
unconditional observation entries** (all `ok=true`): observations are
`connection_state_at_keyboard`, `pager_focus_and_aria_rowindex`, `pager_last_page`,
`dag_label_bbox_compact_overview`. They must not be described as 102 independent pass/fail
assertions. The freshness browser loop checks **all 20 rendered task rows** and the
**first 60 of 300 DAG nodes** (`nodes.slice(0, 60)`; the recorded detail still says
`nodes=300` — see §8.1). DAG label bounding-box checks measure all 300 node labels per
mode and at compact/overview zoom.

---

## 3. Commands and actual results (fresh T-065 session)

All commands ran from `/home/dominik/orchestor` on 2026-12-31. The restricted shell
rejected the canonical env-prefixed forms before execution, recorded honestly below; the
plain allowlisted `python3 -m unittest ...` fallback was used with
`sys.dont_write_bytecode = True` and verified bytecode cleanup.

### 3.1 Executed commands (fresh T-065)

| # | Command (as actually executed) | Exit | Captured result / summary |
| --- | --- | --- | --- |
| 1 | `PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s dashboard/tests -t . -v` | rejected | `{"error":{"type":"permission.rejected","message":"Permission denied: shell"}}` — not executed |
| 2 | `PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest dashboard.tests.test_workflow_api dashboard.tests.test_phase3_routes dashboard.tests.test_phase3_integration dashboard.tests.test_phase3_security -v` | rejected | `{"error":{"type":"permission.rejected","message":"Permission denied: shell"}}` — not executed |
| 3 | `python3 -m unittest dashboard.tests.test_accessibility_static -q` | **0** | `Ran 20 tests in 28.082s` / `OK`; `Phase 3 real-browser accessibility checks: PASS (102 passed, 0 failed, 102 total; served=85 harness=17)`; `[HARNESS] {"failed": 0, "passed": 168, "state": "pass", "statusText": "PASS (168/168)", "total": 168} failures=[]`; modes `desktop1280`, `zoom200_640`, `reflow320` all pass; 4 `[OBSERVE]` entries; payload inertness clean |
| 4 | `python3 -m unittest dashboard.tests.test_workflow_api dashboard.tests.test_phase3_routes dashboard.tests.test_phase3_integration dashboard.tests.test_phase3_security -v` | **0** | `Ran 60 tests in 10.374s` / `OK` (25 workflow_api + 11 phase3_routes + 17 phase3_integration + 7 phase3_security) |
| 5 | `node --test dashboard/tests/frontend/node/*.test.mjs` | **0** | `tests 192`, `pass 192`, `fail 0`, `cancelled 0`, `skipped 0`, `todo 0`, `duration_ms 4474.298575`; WORKFLOW_RENDER_PERF domElements 965; WORKFLOW_FILTER_INTEGRATION_PERF best/median 43.165/54.293, 40.609/40.908, 15.884/16.153 across default-expanded/collapsed/progressive |
| 6 | `python3 -m unittest dashboard.tests.test_phase2_accessibility -q` | **0** | `Phase 2 accessibility checks: PASS (475 passed, 0 failed, 0 gaps, 0 skipped, 475 total)`; `Ran 11 tests in 20.350s` / `OK`; desktop1280/zoom200_640/reflow320 each `pass=124 fail=0`; Phase 2 Node wrappers `tests=121 pass=121 fail=0` |
| 7 | `python3 -m unittest dashboard.tests.test_performance -v` | **0** | `Ran 13 tests in 14.822s` / `OK (skipped=3)`; headless Chromium `perf_harness.html` PASS: layout p95 10.3 ms, render worst p95 60.5 ms, DOM 965/106/189 (T-064 recorded 9.0/68.9 ms; both PASS) |
| 8 | `python3 -m unittest dashboard.tests.test_fixtures.PreflightTests -v` | **0** | `Ran 3 tests in 0.613s` / `OK` |
| 9 | `python3 -m unittest discover -s dashboard/tests -t . -v` | **0** | `Ran 491 tests in 219.049s` / `OK (skipped=3)` — full discovered dashboard Python suite: **488 passed, 3 skipped of 491** (the 20 accessibility tests have no skips; the 3 skips are the default-only performance evidence tests) |
| 10 | `ls -la dashboard dashboard/tests dashboard/tests/frontend dashboard/evidence` | **0** | Only expected source/test/evidence files listed; no `__pycache__`, `.pyc`, `.pyo` or temporary artifacts under `dashboard/` or `dashboard/tests/` |
| 11 | `ls -la /tmp/opencode/node-test.tap` | **0** | Leftover T-031 diagnostic TAP file exists outside the repository: 52,292 bytes, mtime 31 Dec 20:22. T-065 did not create or claim removal of it; it is outside repository/owned paths |

### 3.2 Reconciliation of T-031 rows, counts and timing

- **Unrecorded historical command rows removed:** T-031's result tests array contains six
  commands (targeted `test_accessibility_static -q`; static 16-test targets; Node dot
  reporter; `test_phase2_accessibility -q`; discover `-b -q`; directory `ls`). The
  previous evidence rows for a targeted `RealBrowserPhase3AccessibilityTests` run
  (24.073s) and an `ls /tmp/opencode/node-test.tap` "diagnostic output capture" were not
  in that result array. T-065 ran the full module fresh (#3), the full discovery (#9) and
  verified the leftover TAP file honestly (#11); no unrecorded command is presented as a
  T-031 result.
- **Counts:** T-031 recorded `Ran 490 tests ... OK (skipped=3)` = **487 passed, 3 skipped
  of 490**. Fresh T-065 is `Ran 491 tests ... OK (skipped=3)` = **488 passed, 3 skipped of
  491** (T-064 added the headless perf-harness test). The typo `192/model Node wrapper
  tests` is corrected to **192 Node wrapper tests** (fresh T-065 192/192, 0 fail, 0
  skipped).
- **Assertion vs observation:** 102/102 browser result = **98 failing-capable assertions
  + 4 observations** (not 102 failure-capable assertions); served=85 (81 assertions + 4
  observations), harness=17 assertions.
- **Timing reconciliation:** the old `performance.md` 11.533s vs T-030 result 11.832s
  mismatch is superseded by T-064's refreshed `performance.md` (which records its result
  `Ran 13 tests in 14.435s`) and the fresh T-065 `test_performance` run `Ran 13 tests in
  14.822s` (skipped=3). No 11.533s timing claim remains; minor run-to-run variation is
  expected.
- The full-suite command used plain `-v` (not `-b -q`), discovering the same
  `dashboard/tests` tree as the canonical command.

---

## 4. Real-browser served-shell evidence (Chromium CDP)

A temporary fixture root was built with `dashboard.tests.fixtures.build_large_root`
(`scale-300-project`, 300 tasks) and served by the real dashboard server on loopback with
the real `dashboard/static` root. Chromium ran headless with network resolution restricted
to `127.0.0.1` and no proxy. Checks were run at three modes (fresh T-065 output identical
to T-031):

| Mode | Signal | Viewport | Document/client | Horizontal overflow | View width |
| --- | --- | --- | --- | --- | --- |
| `desktop1280` | 1280x900@1 | `innerWidth=1280` | `clientWidth=1265`, `scrollWidth=1265`, body `scrollWidth=1265` | 0 | 943 |
| `zoom200_640` (200%-zoom equivalent) | 640x450@2 | `innerWidth=640`, DPR 2 | `clientWidth=625`, `scrollWidth=625`, body `scrollWidth=625` | 0 | 575 |
| `reflow320` | 320x800@1 | `innerWidth=320` | `clientWidth=305`, `scrollWidth=305`, body `scrollWidth=305` | 0 | 271 |

`zoom200_640` is an emulated 200%-zoom-equivalent viewport/DPR pair, not a physical
browser zoom-menu action; this limitation is stated explicitly. **1024px is covered only
as a static CSS breakpoint** (media query/static tests), not as an executed browser mode.
No real-browser 20-lane count or real-browser drawer-limitation metric is claimed: 20
waves/lanes come from the fixture/layout/static CSS checks, and drawer freshness/detail
limitation text is covered by Node/static cases and payload inertness.

Shared mode metrics (all three modes passed every check):

- **DOM bounds:** graph DOM elements `965` (cap 1200), table-host elements `1062` (cap
  3000), rendered task rows `20` per page of 300; 300 SVG task nodes per mode.
- **Targets:** 40 visible HTML interactive controls checked per mode against the test's
  **23.5px failure tolerance** (the CSS `--target-min: 24px` token and selector rules are
  statically checked; the actual minimum HTML control dimension is **not recorded** —
  testing Low in §8.4). 300 SVG task nodes per mode with minimum node box size
  `144.09x47.05` (desktop), `128.63x42` (200%), `164.76x53.8` (320px); SVG node boxes
  remain ≥42px high (well above the 24px minimum).
- **Contrast:** 101 visible Phase 3 text samples per mode, minimum ratio `5.41:1`, zero
  failures below 4.5:1; focus token non-text contrast check passed ≥3:1 (Phase 2 token
  ratios on `--color-bg`/`--color-surface`/`--color-surface-alt`: `6.41`, `6.70`, `6.12`).
- **DAG label bounding boxes:** 300 node labels measured per mode against their node rects,
  `maxOverflow=0`, no overflowing task; compact/overview keyboard zoom (`zoom=0.512`) also
  measured 300 labels with `maxOverflow=0`, `bad=[]`.
- **Headings and landmarks:** document headings `17` (single visible `h1`, no heading-level
  skips), view headings `10` (view starts at `h2`, no `h1` in view); header/main/footer/navs
  labelled; `main#main-content tabindex="-1"`; skip link first.
- **Structure/regions:** workflow view labelled; visible navs/regions/search/toolbars
  labelled; all visible controls/nodes have accessible names; table alternative visible as
  semantic `role=grid` with caption/scope headers; accessible wave table visible; pager
  present; skip link `href="#workflow-task-table"` and table focusable (`tabindex="-1"`,
  `data-skip-target="true"`) with focus-visible styling.
- **Focus-visible:** skip link, viewport control and table target all matched
  `:focus-visible` with solid >=2px outline (production CSS uses 3px solid `--color-focus`
  + offset).
- **Freshness/limitations:** all nine freshness legends present; **all 20 rendered task
  rows** and the **first 60 of 300 DAG nodes** (`nodes.slice(0, 60)`) expose state/icon/
  text or ARIA label, reason, last-evidence/no-timestamp text, and the ACTIVE-not-liveness
  limitation; dependency/serialization legends state no proof of parallel execution and
  ownership-mode serialization; VERIFIED and derived-authority limitations present. The
  full 300-node freshness loop is not executed in browser; the check detail prints
  `nodes=300` while sampling 60 nodes (§8.1).
- **Resources:** same-origin only, no external elements or URLs; shell live region starts
  empty; filter live region starts empty; selection/status/filter regions are polite;
  connection status text/banner matches the actual connection state.
- **Connection state in headless run:** initial state settled to `polling` with 0 resource
  entries for `/events` and no `/events` server log lines (the mock/test headless
  environment did not establish EventSource; the automatic polling fallback is truthful and
  displays “Live updates via polling” plus the “Live stream unavailable; polling for updates
  automatically.” banner). SSE EventSource protocol/reconnect handling is covered by the
  existing Python SSE tests and the Phase 3 Node `sse-client` wrapper cases, not by a live
  `/events` connection in this headless run.

### 4.1 Keyboard walkthrough (no mouse; served shell)

Executed with CDP `Input.dispatchKeyEvent` / `Input.insertText`, after allowing the initial
refresh to settle (see §8 in-flight-refresh advisory). All checks passed unless marked as
an observation. **Browser-driven coverage is narrower than the full walkthrough list:**
DAG-node Enter/Space activation, direct project-switcher link activation, drawer
loading/error/retry injection and reduced-motion were not driven in Chromium; see §8.1.

| Step | Action | Observed result |
| --- | --- | --- |
| Skip to main | First `Tab`, then `Enter` | First focus is `a.skip-link`; `Enter` moves focus to `main#main-content` and keeps the route hash unchanged |
| Skip graph to table | Activate in-view `Skip graph to accessible task table`; press `Tab` | Focus lands on `#workflow-task-table` (`tabindex="-1"`, class-coordinated outline), route hash unchanged; next `Tab` enters the first focusable task row with the table remaining `tabindex="-1"` |
| Project switcher / tabs | Tab traversal through project switcher/tabs; keyboard-only Tab+Enter to Documents | `Project switcher` and `Project views` navs labelled, `aria-current` on current project/tab, project-scoped route; Documents opens via Tab+Enter. **Direct project-switcher link Enter activation is not separately asserted**; Phase 2 browser walkthrough (fresh §3 #6) independently confirms shell project switcher/tab sequences, reverse Shift+Tab, route preservation and no keyboard trap across all eight Phase 2 screens |
| Filters | Tab to search input; type `Fixture task T-300`; wait 0.55s; Tab to `Clear all filters`; `Enter` | Focus stays on labelled `filter-search` after typing; rows collapse to `["T-300"]`, counts show `1 of 300`; `Clear all filters` restores 20 rows and `300 tasks`, focus returns to the labelled search control |
| Collapse / expand | Tab to a collapse control; `Enter`; `Enter` | Focus stays on the same collapse control; `aria-expanded` flips `true` → `false` → `true`, node count drops from 300 to an intermediate count then returns to 300, control identity preserved |
| Graph region pan | Focus `workflow-graph-region`; `ArrowRight` | `data-pan-x` changes and focus remains on the graph region |
| Node viewport shortcuts | Focus a DAG node; `=`, `0`, `-` twice, `R`, `F`, `0`, `ArrowRight` | `=` zooms in and keeps focus/task id on the node; `0` resets zoom to 1 with drawer closed; `-` zooms out to compact/overview semantic level and restores focus to the same node after semantic rebuild; `R` resets zoom to 1 keeping node focus; `F` fits within bounds 0.25–3.0; arrow keys move node focus without changing viewport zoom. **Node Enter/Space activation is not driven here** (covered by Node `workflow-view: graph roving tabindex, Enter/Space selection...` and table `Arrow/Home/End/Enter/Space` cases) |
| Drawer open / Escape | Focus a **table row**; `Enter`; `Escape` | Enter opens dialog with `role=dialog`, `aria-modal=true`, existing `aria-labelledby`/`aria-describedby`, task detail rendered, focus on `drawer-close`; graph section becomes `inert` + `aria-hidden=true`; Escape closes the dialog, removes inert/aria-hidden and returns focus to the originating task row/task id. **No Space activation and no graph-node activation are claimed**; the close control itself is Node/static-covered |
| Drawer loading/error/retry | Static harness demo + shared Node cases | Loading state has `role=status` polite live region, error state has `role=alert` structured panel, and Retry button markup in the harness/static checks; Node cases cover loading/error/retry rendering and safe payload text. A real-browser forced network-failure retry was **not** driven (see §8); error/retry focus recovery remains a W6 Low |
| Pager | Focus `Next task page`; CDP Enter (`text="\r"`) | Page index advances to page 2; range reads `Showing tasks 21-40 of 300 (page 2 of 15)`; focus remains on the enabled Next button. Observation: rendered rows have no `aria-rowindex` (`[null, null, null]`) — recorded as residual W6 Low |
| Pager last page | Navigate to last page via pager | Page index `14`, range `Showing tasks 281-300 of 300 (page 15 of 15)`, Next disabled (`disabled=true`, `aria-disabled=true`); focus drops to `body` — recorded as residual W6 Low |
| SSE status / live region | Observe connection state; invoke `handleStateChanged` with an alternate revision | Connection state `polling` with truthful status/banner; shell live region initially empty; refresh applied and announces `Dashboard updated...`; announcement queue `dropped=0`; connected/reconnecting/polling/disconnected text + banner states passed in all modes |
| Documents without mouse | Tab to `Documents` project tab; `Enter`; Tab to a document select button; `Enter` | `documents-view` mounts via keyboard; document selection opens via Enter; reader heading levels stay within h4–h6 with no depth jump, content label is non-heading, revision and derived-authority limitation text present |

---

## 5. 320px / 200% reflow checklist

| Check | Method / evidence | Result |
| --- | --- | --- |
| 320px shell/workflow no page-level horizontal scroll | Served Chromium 320x800@1: document/body `scrollWidth=305` vs `clientWidth=305`, view width 271 | **PASS** |
| 320px graph/table internal scrolling, no content hidden | Static CSS: `overflow-x:auto`, `max-height` internal scroll, no `display:none` inside `@media (max-width:320px)`, table/grid visible; browser DAG labels fit (`maxOverflow=0`) and rows 20 | **PASS** |
| 320px collapse toolbar compact/scrollable for 20 waves | CSS `.wf-collapse-controls` `max-height:10rem`, `overflow-y:auto`; browser collapse keyboard check passed; 20 waves/lanes are fixture/static-CSS facts, not a real-browser lane metric | **PASS** |
| 320px filters wrap without overflow | `filters.css` `min-width:0`, `overflow-wrap:anywhere`, max-width breakpoints; browser filter interaction passed at desktop; 320px mode no horizontal scroll | **PASS** |
| 320px target sizes >=24px | 40 HTML controls/mode checked against 23.5px tolerance (24px CSS token static; actual minimum HTML dimension not recorded); 300 SVG nodes min height 42–53.8px across modes | **PASS (tolerance/documentation Low)** |
| 320px skip link/table target/visible focus | Focus-visible checks in all three modes; skip/table focus checks passed | **PASS** |
| 200% zoom-equivalent 640x450@DPR2 no horizontal scroll | Document/body `scrollWidth=625` vs `clientWidth=625`; view width 575; no overflow | **PASS** |
| 200% zoom-equivalent targets/contrast/labels | 40 HTML target controls (23.5px tolerance), min node 128.63x42, 300 labels `maxOverflow=0`, 101 contrast samples min 5.41, focus-visible checks | **PASS** |
| 200% harness page no horizontal scroll | Harness Chromium at 640x450@2: document/body scroll width vs client width difference <=1 | **PASS** |
| 320px harness page no horizontal scroll + target sizes | Harness Chromium at 320x800@1 re-ran harness reflow/target checks | **PASS** |
| 1024px breakpoint | Static CSS media query/selector checks only; **not driven in a browser**; no 1024px browser overflow assertion is claimed | **STATIC ONLY** |
| Emulated vs physical zoom | 640x450@DPR2 is a scripted 200%-zoom-equivalent viewport, not a physical browser zoom menu; Firefox not driven | **LIMITATION** |

---

## 6. FR-011 malicious payload / escaping evidence

### 6.1 Static sink and text-only renderer checks

- Phase 3 renderer sources scanned for unsafe sinks: `innerHTML`, `outerHTML`,
  `insertAdjacentHTML`, `insertAdjacentText`, `document.write`/`writeln`, `new Function`,
  `eval(`, `srcdoc`, `setAttribute("style")`, and unsafe `createElement` of
  `script/style/iframe/object/embed/link/meta/base/template`: **no hits**.
- Renderers use safe DOM creation/append and text props (`domCore.createElement`,
  `domCore.appendChildren`, text nodes), with `BLOCKED_ATTRIBUTES`, `BLOCKED_HTML_TAGS`,
  `isSafeUrlAttributeValue`, event-handler rejection in `dom.mjs`; DAG attribute text uses
  `DANGEROUS_SCHEME_RE`, `attributeText`, `safeDomId`; drawer uses `cleanAttrText`;
  workflow uses `attrText` and validates recovery-link hrefs; DAG model HTML fields are
  escaped with `escapeHtml`/`escapeDisplay`.
- Review/finding rendering segments and task detail/review card renderers contain no
  anchors/hrefs and no `raw: true`; workflow creates at most validated recovery anchors.

### 6.2 Payload classes executed against real renderers (Node)

The explicit FR-011 payload strings include:

`<script>alert("xss")</script>`, `<img src=x onerror="alert(1)">`,
`<iframe src="javascript:alert(1)"></iframe>`, `javascript:alert(1)`,
`data:text/html,<script>alert(2)</script>`, `vbscript:msgbox(1)`, `file:///etc/passwd`,
`<a href="javascript:alert(3)" onclick="alert(4)">link</a>`, `onerror="alert(1)"`,
`onclick="alert(4)"`, plus raw HTML/URL payloads in task
title/objective/description/expected output/inputs/acceptance/notes/tests/deliverables/owned
paths/assignment override/review summary/finding
description/evidence/component/fix/acceptance.

`Phase3StaticAccessibilityTests.test_09_explicit_fr011_payload_rendering_drawer_and_reviews`
ran the shared case entries for:

- workflow “malicious state fields render as inert text” (workflow view/graph/table/reviews),
- drawer “safe text-only rendering”,
- drawer “malformed ids”,

via `node --test`-style module execution against the real
`workflow.mjs`/`task-drawer.mjs` renderers. Exit 0; the test asserts the selected case
names appear in output and `RUN=[3-9]` (at least three cases executed). All rendered
payload occurrences remain inert text and safe text-only fallback for malformed ids.

### 6.3 Real Chromium DOM payload result

`RealBrowserPhase3AccessibilityTests.test_03_served_payload_inertness_real_dom` mounted
the real workflow view in Chromium with malicious values in workflow
nodes/waves/reviews/findings and task detail fields (including drawer notes, tests, owned
paths, deliverables, assignment override) and opened the task drawer
(`handle.selectTask`). Captured result (fresh T-065 identical):

```json
{"allowedScripts": 0, "anchors": ["#workflow-task-table"], "badAnchors": [], "badAttributes": [], "badUrls": [], "forbiddenTags": [], "missingInert": []}
```

- No forbidden live tags (`script`, `iframe`, `img`, `object`, `embed`, `style`, `link`,
  `meta`, `base`, `form`) inside the render container.
- No `on*` event-handler attributes, no dangerous scheme/raw-script/external URL attribute
  values.
- The only rendered anchor in the container is the safe internal `#workflow-task-table`
  skip link; no dynamic review/finding/detail anchor is created.
- Every payload token (`<script>`, `<img ... onerror>`, `<iframe ...>`, `javascript:`,
  `data:text/html`, `vbscript:`, `file:///...`) is present as inert text.
- Harness static and browser payload check (`harness.malicious_payload_inert`) also passed
  with `liveScripts=0`, `dangerousTags=0`, `badAttrs=[]`.

---

## 7. WCAG 2.2 AA checklist (manual + automated evidence)

Status values: **PASS** = scripted/static/browser evidence passed; **PARTIAL** = primary
path verified with documented residual Low/limitation; **GAP/LIMITATION** = not verified by
available tooling/human review. This is not a formal conformance audit.

| WCAG 2.2 (A/AA) criterion | Evidence | Status |
| --- | --- | --- |
| 1.1.1 Non-text Content | Decorative SVG/icon spans `aria-hidden`; status/freshness badges add visible/ARIA text and icons; graph nodes and controls have accessible names; harness check labelled controls | **PASS** (scripted) |
| 1.3.1 Info and Relationships | Landmarks/regions/nav labels, heading outline, labels/for, table role=grid + caption + scope + `aria-rowcount`, dialog labels/describedby, list/legend structure | **PASS**, with residual ARIA-semantics Low (redundant `aria-activedescendant`, collapse `aria-controls` to `aria-hidden` SVG ids) |
| 1.3.2 Meaningful Sequence | DOM order matches visual reading; skip links land on main/table; table alternative visible and focusable | **PASS** |
| 1.3.4 Orientation | No orientation lock in CSS; responsive 320px/200% layout checked | **PASS** (no orientation-specific test) |
| 1.3.5 Identify Input Purpose | Search/select are read-only workflow filters (`type=search`, autocomplete off), not personal-data inputs | **N/A** |
| 1.4.1 Use of Color | Non-color icon + text labels + ARIA for status/freshness/gates; freshness/limitations text and legends | **PASS** |
| 1.4.3 Contrast (Minimum) | 101 workflow samples min 5.41:1; Phase 2 81 samples min 5.23:1; contrast computed from rendered styles | **PASS** (automated computed-light; no human visual check) |
| 1.4.4 Resize Text | 200%-zoom-equivalent 640x450@DPR2; no horizontal overflow; text/control size preserved | **PASS** with emulation limitation |
| 1.4.10 Reflow | 320px browser reflow no horizontal page scroll, internal graph/table scrolling, no content hiding; 1024px only static CSS breakpoint; no 1024px browser check claimed | **PASS (320px browser + static breakpoints)** |
| 1.4.11 Non-text Contrast | Focus token contrast >=3:1 (6.41/6.70/6.12 on base/surface/surface-alt); focus outline 3px; control borders not exhaustively audited | **PARTIAL** |
| 1.4.12 Text Spacing | CSS wrapping/min-width/overflow-wrap/breakpoints; no injected WCAG text-spacing stylesheet test | **GAP/LIMITATION** |
| 1.4.13 Content on Hover or Focus | Graph tooltips/collapse/drawer use native/visible text; hover-only dismissal behavior not separately scripted | **PARTIAL / not exhaustively verified** |
| 2.1.1 Keyboard | Skip, project tabs, filters, collapse, graph pan/zoom, node shortcuts, table-row drawer ready/Escape, pager, refresh, documents verified in Chromium; DAG-node Enter/Space, direct project-switcher activation, drawer loading/error/retry and reduced-motion not driven in Chromium (Node/static covered) | **PASS on primary path; documented gaps/residual Lows** |
| 2.1.2 No Keyboard Trap | Drawer traps focus within dialog and Escape closes; Phase 2 shell no-trap walkthroughs re-run green | **PASS** (scripted) |
| 2.1.4 Character Key Shortcuts | Single-character viewport shortcuts (`+ = - _ 0 R F`) scoped to focused graph region/node in Node/static/browser checks; filter typing works without triggering shortcuts | **PASS** (browser verified node shortcuts; full shortcut-vs-input matrix covered by Node cases) |
| 2.2.1 Timing Adjustable | No time limits or session countdown; updates are refresh/polling | **N/A** |
| 2.2.2 Pause, Stop, Hide | No auto-moving/blinking content; reduced-motion disables transitions/animations smoothly (static/Node metadata verified; not driven in real Chromium) | **PASS (static/Node; real-browser reduced-motion not driven)** |
| 2.3.1 Three Flashes or Below Threshold | No flashing content; reduced-motion rules | **N/A / PASS** |
| 2.4.1 Bypass Blocks | First Tab skip link → Enter main; in-view skip graph link → focusable task table; harness same | **PASS** |
| 2.4.2 Page Titled | Document title and single visible `h1` per page/harness; heading checks | **PASS** |
| 2.4.3 Focus Order | Logical skip → nav/tabs → workflow controls → graph/table → drawer/pager; Escape returns to origin; pause/return issues noted | **PARTIAL** — last-page pager focus drops to body and error/retry focus recovery remain W6 Lows |
| 2.4.4 Link Purpose | Nav/project/tab/breadcrumb/skip/recovery links have text/accessible names; no ambiguous image-only links | **PASS** |
| 2.4.6 Headings and Labels | Heading outline no skips, view starts h2, single h1, labels on controls/filters/drawer/toolbar | **PASS** |
| 2.4.7 Focus Visible | 3px solid `--color-focus` + offset in all Phase 3 CSS; browser skip/viewport/table focus-visible checks; Phase 2 shell checks | **PASS** |
| 2.4.11 Focus Not Obscured (Minimum) | No dedicated occlusion/overlap probe against sticky bars/drawer; focus-visible and drawer inert checked | **GAP/LIMITATION** |
| 2.5.1 Pointer Gestures | No multipoint/path-only gesture required; graph pan has arrow-key alternative | **PASS** |
| 2.5.2 Pointer Cancellation | Native button activation/click handlers; not separately scripted for pointer-cancel | **PARTIAL / not exhaustively verified** |
| 2.5.3 Label in Name | Visible labels/aria labels match (`Search task id...`, `Task status`, `Zoom in`, `Next page`, etc.), static + browser labelled/control checks | **PASS** (sampled) |
| 2.5.4 Motion Actuation | No motion-actuated controls | **N/A** |
| 2.5.7 Dragging Movements | No drag-only required operation; panning has keyboard Arrow keys (browser verified) and controls | **PASS** |
| 2.5.8 Target Size (Minimum) | 24px min token and CSS rules static; browser checks use 23.5px failure tolerance for 40 HTML controls/mode; actual min HTML dimension not recorded; 300 SVG nodes min heights 42–53.8px | **PARTIAL (threshold tolerance/documentation Low)** |
| 3.1.1 Language of Page | `<html lang="en">` static check on shell/harness | **PASS** |
| 3.2.1 On Focus | Focus only shows focus/selection state; filter/drawer/graph changes require activation/input | **PASS** (scripted) |
| 3.2.2 On Input | Filter input updates results after debounce without unexpected navigation; select filters apply in place | **PASS** |
| 3.3.1 Error Identification | Drawer error region has `role=alert`, structured text; static/Node; error state not forced in served browser | **PARTIAL** (static/Node verified; real-browser error injection not run) |
| 3.3.2 Labels or Instructions | Labels + help text + accessible descriptions on filters, toolbar, graph, drawer, table | **PASS** |
| 3.3.3 Error Suggestion | Retry button present for retryable drawer errors; static/Node; focus recovery after retry failure is an open Low | **PARTIAL** |
| 4.1.2 Name, Role, Value | Labels/roles/states: buttons `type=button`, `aria-expanded`, `aria-pressed`, `aria-selected`, graph/table/drawer roles, dialog `aria-modal`, `aria-current`, `aria-keyshortcuts`; static/browser passed | **PASS**, with residual ARIA-semantics Low and missing row `aria-rowindex` |
| 4.1.3 Status Messages | Polite/atomic shell/filter/selection/viewport live regions, initial suppression, coalescing/throttle/dedupe; refresh announcement browser-passed with `dropped=0` | **PASS**, with residual chattiness Low |
| 2.4.5 Multiple Ways | Not a standalone content site; persistent project switcher, project tabs, breadcrumb and direct hash routes provide navigation | **N/A / by design** |

---

## 8. Honest limitations, residual W6/W7 Low advisories and untested areas

### 8.1 Tooling, environment and real-browser walkthrough gaps (Q-002)

- No axe-core, pa11y, Playwright or other automated WCAG scanner was installed or
  available; no rule-engine conformance score is claimed.
- Only Chromium headless 156 was driven via CDP. Firefox 153.9.0esr was detected but not
  driven; cross-browser rendering/focus differences are not measured.
- No human screen-reader (NVDA/JAWS/VoiceOver/Orca) or sighted manual walkthrough was
  performed; announcements are verified through live-region DOM/ARIA and queue behavior,
  not by listening to assistive technology.
- The “200%” check is a scripted 640x450@DPR2 emulation, not physical browser zoom UI or
  OS text scaling; 320px reflow is direct viewport emulation. **1024px is a static CSS
  breakpoint only**, not a browser mode.
- In the headless served-shell run, EventSource did not establish `/events` (connection
  state settled to `polling`, `/events` resource entries = 0); the truthful polling
  fallback was verified in-browser, while EventSource
  connect/reconnect/coalescing behavior is verified by the existing Python SSE tests and
  Node `sse-client` wrappers.
- The harness runs **168** shared testkit cases in the browser; the full Node wrapper
  suite reports **192** tests because 12 wrapper files include wrapper-only/static cases
  not all executed through testkit. Both suites pass; counts are intentionally not
  conflated.
- **Real-browser result accounting:** 102 total reported = **98 failing-capable assertions
  + 4 unconditional observation entries** (`ok=true`). Observations (connection state,
  pager focus/aria-rowindex, pager last page, compact-overview label bbox) are not
  pass/fail assertions.
- **Sample sizes:** freshness checks cover **all 20 rendered task rows** and only the
  **first 60 of 300 DAG nodes** (`nodes.slice(0, 60)`); the emitted detail still prints
  `nodes=300` but the loop samples 60. DAG label bounding boxes measure all 300 labels per
  mode and at compact/overview zoom. The phrase "every rendered task row and graph node"
  formerly used in this file was imprecise and is corrected here.
- **DAG-node Enter/Space activation** is not driven in the served Chromium walkthrough
  (drawer opens by Enter on a table row only; no Space, no graph-node activation). Node
  cases `workflow-view: graph roving tabindex, Enter/Space selection...` and
  `table roving-tabindex/Arrow/Home/End/Enter/Space...` cover those interactions.
- **Project-switcher link activation:** the keyboard walkthrough tabs through the project
  switcher/tabs to the filters and opens the Documents tab via Enter; direct Enter
  activation of a project-switcher link is not separately asserted in the Chromium
  walkthrough (Phase 2 shell tab-sequence/keyboard walkthrough re-run in §3 #6 covers shell
  tab sequences, Shift+Tab, route preservation and no keyboard trap).
- **Drawer loading/error/retry:** real-browser walkthrough exercises the **ready** drawer
  path plus Escape/focus return; loading/error/retry markup and behavior are covered by
  static harness checks and shared Node cases, not by a forced network-failure injection
  in the served Chromium session. The harness demo shows loading/error/ready children
  simultaneously inside the hidden dialog (UX Low; manual reviewers must account for it).
- **Reduced-motion:** verified by static CSS/Node metadata checks (transition/animation
  reductions and `prefers-reduced-motion` guards); not driven in a real Chromium
  emulated-reduced-motion session.
- **a11y_harness interactive scope:** only load results/168 shared cases, landmarks,
  heading/label/table/dialog/payload checks, first Tab/Enter skip link, and 320px /
  640x450@DPR2 reflow are interactively driven; the rest of the written walkthrough list
  is static markup.
- **Target sizes:** real-browser HTML checks use a 23.5px failure tolerance while WCAG
  2.5.8 requires 24 CSS px; the CSS 24px token/rules are statically checked, SVG nodes
  min heights are measured (42–53.8px), and the actual minimum HTML control dimension is
  not recorded. The earlier "all >=24px" phrasing is corrected to this precise statement.
- **Chromium sandbox note:** the headless Chromium harness is launched with `--no-sandbox`
  (test harness only; host resolver restricted to 127.0.0.1, temporary profile, no proxy);
  this reduces test-process isolation on shared/CI hosts (W7 security Low) and is an
  accepted limitation, not a production configuration.
- **Performance timings:** the 35 benchmark frontend metrics (including full mounted
  filter-update/table and workflow view render) use **deterministic Node fake DOM**, not
  real browser layout/paint. T-064's headless Chromium `perf_harness.html` PASS validates
  the shared `measure_layout.mjs` layout/integrated render path only (T-064 layout p95 9.0
  ms / render worst 68.9 ms / DOM 965/106/189; fresh T-065 10.3 ms / 60.5 ms /
  965/106/189). No real-browser filter-inclusive full-view timing is claimed. The old
  11.533s vs 11.832s timing mismatch is superseded by T-064's refreshed `performance.md`
  (14.435s) and fresh T-065 14.822s (`test_performance` 13 tests, skipped=3).
- **Leftover TAP diagnostic:** T-031's diagnostic `node --test --test-reporter=tap
  --test-reporter-destination=/tmp/opencode/node-test.tap` left `/tmp/opencode/node-test.tap`
  (52,292 bytes, verified by `ls -la` in fresh T-065). It is outside the repository and
  outside T-065's owned paths; T-065 acknowledges it, did not recreate it, and did not
  write or delete non-owned paths.
- **Restricted shell:** the prefixed `PYTHONDONTWRITEBYTECODE=1 python3 -B` forms for
  discovery and the Phase 3 target suite were rejected by the restricted shell before
  execution and are not claimed as run; plain allowlisted unittest commands were used with
  `sys.dont_write_bytecode = True` and process-scoped cleanup.
- Full-suite fresh T-065 run reported `Ran 491 tests ... OK (skipped=3)` (488 passed, 3
  skipped); no skip was reported in the 20 accessibility tests. The three skips belong to
  the intentional default-only `DefaultPerformanceEvidenceTests` run explicitly in T-064.
- An in-flight initial refresh/polling focus-restore race was observed during development:
  keyboard checks wait 2.5s for the initial refresh to settle before measuring focus. This
  suggests a refresh completing mid-navigation could restore focus to a previous target;
  the production focus-restore logic is outside T-031/T-065 ownership and remains a
  residual risk/Low for follow-up.

### 8.2 W6 gen2 UX/UI Low advisories (production files outside T-031/T-065 owned paths)

None of these are Blocker/High/Mid (W6 gen2 review passed), and none was fixed in
T-031/T-065 because these tasks own only test/evidence/harness artifacts. They are
recorded so reviewers do not mistake passing checks for remediation:

1. **DAG label bounding boxes:** real-browser T-031/T-065 measurement of all 300 fixture
   nodes shows `maxOverflow=0` at desktop/200%/320px and at compact/overview zoom (0.512).
   A synthetic wide-glyph/uppercase stress label was not added; the theoretical estimator
   risk remains a Low.
2. **Selection live region chattiness:** the polite selection status can be rewritten on
   pure roving node focus; not fixed. T-031 recorded live-region queue/shell behavior, not
   a screen-reader listener trace.
3. **Error/retry focus recovery:** if the captured retry button disappears after success
   or failure re-renders, focus can drop to body; not fixed and not injected in
   served-browser T-031/T-065. Static/Node error states exist.
4. **Disabled pager/viewport controls lose focus:** observed in the served-browser pager
   last-page check — `active.tag="body"` when Next becomes disabled; not fixed.
5. **Empty/no-plan state toolbar/message/skip fallback:** remains unowned; T-031/T-065 did
   not run a no-plan empty-state visual walkthrough in Chromium.
6. **ARIA semantics:** roving DOM focus plus redundant ancestor `aria-activedescendant`,
   and collapse `aria-controls` pointing at `aria-hidden` SVG lane/group ids, remain;
   browser/Node functional behavior passes but screen-reader announcement quality is a
   known Low.
7. **Shell legacy `IN_PROGRESS` wording:** shell footer/legend still says “currently
   executing” in unowned `dashboard/static/index.html` / `app.mjs`, while workflow
   freshness legend correctly states evidence-based/non-liveness semantics; not fixed.
8. **Filter instruction wording:** production filter instructions still say “Filters update
   the workflow immediately” although search is debounced (~120ms); harness demo documents
   the accurate “Search updates shortly after typing; select filters apply immediately.”
   Production file is unowned; not fixed.
9. **Missing row `aria-rowindex`:** served-browser observation shows rendered task rows
   return `[null, null, null]` for `aria-rowindex`; `aria-rowcount` and pager range text
   are present and partially compensate. Not fixed.

### 8.3 WCAG checklist gaps remaining for future/manual verification

- 1.4.12 Text Spacing: no injected spacing-override test.
- 1.4.13 Content on Hover/Focus: tooltip/popover persistence and dismissal not scripted.
- 2.4.11 Focus Not Obscured: no sticky-header/drawer occlusion measurement.
- 2.5.2 Pointer Cancellation: not separately scripted.
- Human screen-reader/VoiceOver/NVDA pass and Firefox run remain recommended before
  claiming formal WCAG 2.2 AA conformance.

### 8.4 Additional W7 gen1 Low advisories / residual notes

- `_assert_selected` in `test_accessibility_static.py` fails only if matched checks fail or
  the selected list is empty; it does not assert every required fragment matched at least
  once (test-robustness Low). All named checks were present in the fresh 102-check output.
- Target-size threshold leniency (23.5px vs 24px) and unrecorded actual minimum HTML
  control dimension (testing Low) — documented in §4/§7/§8.1.
- Drawer loading/error/retry real-browser failure injection not added (testing/code/UX
  Lows); drawer ready path + static/Node coverage only.
- DAG-node Enter/Space, project-switcher activation and reduced-motion not driven in
  Chromium (UX Low); Node/static coverage exists.
- a11y_harness.html interactive demo scope/loading/error/ready simultaneous dialog children
  (UX Low); static checks pass.
- Residual W7 security Low: nested `history.details.session` canary via direct
  `redaction.redact()` (Phase 3 endpoints do not serialize history details) and no
  Phase-3-specific symlink request test (shared/Phase 2 coverage); performance snapshot
  coverage now includes stable non-secret `docs/*` and `orchestration/*` paths after T-064;
  Chromium `--no-sandbox` note above.
- Q-004 measurement is complete (T-064 `performance.md`: 35/35 pass, 0 miss, 0 unverified;
  `measurement_complete: true`, `all_budgets_met: true`), but `PLANNING/discovery.json`
  Q-004 remains `PENDING_MEASUREMENT` because discovery is immutable/read-only and not
  edited by T-031/T-064/T-065; final governance/acceptance should reconcile after review.

---

## 9. Reproduced signature output (fresh T-065 command #3)

```text
----------------------------------------------------------------------
Ran 20 tests in 28.082s

OK
Phase 3 real-browser accessibility checks: PASS (102 passed, 0 failed, 102 total; served=85 harness=17)
  [MODE] desktop1280: viewport={"clientWidth": 1265, "dpr": 1, "innerHeight": 900, "innerWidth": 1280} metrics={"connectionState": "polling", "contrastMin": 5.41, "contrastSamples": 101, "dagLabelBBox": {"checked": 300, "maxOverflow": 0, "worstTask": ""}, "docHeadings": 17, "graphDomElements": 965, "initialShellLiveText": "", "reflow": {"bodyScrollWidth": 1265, "clientWidth": 1265, "innerWidth": 1280, "scrollWidth": 1265, "viewWidth": 943}, "renderedTaskRows": 20, "svgNodeTargets": {"count": 300, "minHeight": 47.05, "minWidth": 144.09}, "tableHostElements": 1062, "targetChecked": 40, "viewHeadings": 10}
  [MODE] zoom200_640: viewport={"clientWidth": 625, "dpr": 2, "innerHeight": 450, "innerWidth": 640} metrics={"connectionState": "polling", "contrastMin": 5.41, "contrastSamples": 101, "dagLabelBBox": {"checked": 300, "maxOverflow": 0, "worstTask": ""}, "docHeadings": 17, "graphDomElements": 965, "initialShellLiveText": "", "reflow": {"bodyScrollWidth": 625, "clientWidth": 625, "innerWidth": 640, "scrollWidth": 625, "viewWidth": 575}, "renderedTaskRows": 20, "svgNodeTargets": {"count": 300, "minHeight": 42, "minWidth": 128.63}, "tableHostElements": 1062, "targetChecked": 40, "viewHeadings": 10}
  [MODE] reflow320: viewport={"clientWidth": 305, "dpr": 1, "innerHeight": 800, "innerWidth": 320} metrics={"connectionState": "polling", "contrastMin": 5.41, "contrastSamples": 101, "dagLabelBBox": {"checked": 300, "maxOverflow": 0, "worstTask": ""}, "docHeadings": 17, "graphDomElements": 965, "initialShellLiveText": "", "reflow": {"bodyScrollWidth": 305, "clientWidth": 305, "innerWidth": 320, "scrollWidth": 305, "viewWidth": 271}, "renderedTaskRows": 20, "svgNodeTargets": {"count": 300, "minHeight": 53.8, "minWidth": 164.76}, "tableHostElements": 1062, "targetChecked": 40, "viewHeadings": 10}
  [OBSERVE] browser.desktop1280.observe.connection_state_at_keyboard: {"connection": "polling", "resources": 0}
  [OBSERVE] browser.desktop1280.observe.pager_focus_and_aria_rowindex: {"active": {"cls": "wf-control.wf-table-page-next", "id": "", "label": "Next task page", "role": "task-table-page-next", "tag": "button", "taskId": "", "zoom": ""}, "ariaRowindex": [null, null, null], "rangeText": "Showing tasks 21-40 of 300 (page 2 of 15)"}
  [OBSERVE] browser.desktop1280.observe.pager_last_page: {"active": {"cls": "", "id": "", "label": "Skip to main content Autonomous Orchestration Dashboard \ud83d\udd12 Read-only \u2302 Localhost", "role": "", "tag": "body", "taskId": "", "zoom": ""}, "nextDisabled": {"ariaDisabled": "true", "disabled": true}, "pageIndex": "14", "rangeText": "Showing tasks 281-300 of 300 (page 15 of 15)"}
  [OBSERVE] browser.desktop1280.observe.dag_label_bbox_compact_overview: {"bad": [], "checked": 300, "maxOverflow": 0, "semantic": "compact", "worst": "", "zoom": "0.512"}
  [PAYLOAD] {"allowedScripts": 0, "anchors": ["#workflow-task-table"], "badAnchors": [], "badAttributes": [], "badUrls": [], "forbiddenTags": [], "missingInert": []}
  [HARNESS] {"failed": 0, "passed": 168, "state": "pass", "statusText": "PASS (168/168)", "total": 168} failures=[]
```

The full log contained the complete per-mode objects shown in §4; the summary line
above reports 102 entries = 98 failing-capable assertions + 4 observations.

## 10. Recommendations

1. Schedule a small unowned production follow-up for the W6 Low items in §8.2
   (pager focus/`aria-rowindex`, error/retry focus fallback, selection live-region dedupe,
   redundant ARIA attributes, shell/legend wording, filter instruction wording,
   empty-state toolbar/message, DAG clip/conservative label estimate) and W7 Lows
   (target 24px strictness, DAG-node/project-switcher/reduced-motion/drawer error-retry
   real-browser coverage, harness dialog simultaneous states, `_assert_selected`
   per-fragment assertion, objective cap, gate accept parity, worst-case task-detail
   payload).
2. Before a formal WCAG 2.2 AA claim, run a manual screen-reader + Firefox + physical 200%
   zoom pass and, if approved, an axe/pa11y scan in a non-restricted environment.
3. Keep the 20-test accessibility unittest module and harness in the canonical Python
   discovery suite; re-run `a11y_harness.html` and the Chromium served-shell checks after
   any Phase 3 workflow UI change.
4. Orchestrator/planner/final governance: reconcile `PLANNING/discovery.json` Q-004 from
   `PENDING_MEASUREMENT` to `ANSWERED`/`PASS` referencing `dashboard/evidence/performance.md`
   after review (measurement complete 35/35; discovery immutable/not edited by these tasks).
5. T-065 edited only `dashboard/evidence/phase3-acceptance.md` and
   `dashboard/evidence/accessibility.md` (plus required result JSON); no source/test/
   protected/discovery files were changed and no bytecode/unowned artifacts were left in
   the repository. Leftover `/tmp/opencode/node-test.tap` is acknowledged as an external
   T-031 diagnostic (52,292 bytes).
