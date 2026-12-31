# Phase 2 Accessibility Evidence (T-022B / T-056 / T-058)

- **Tasks:** T-022B — original Phase 2 accessibility evidence; T-056 — refreshed evidence after W4
  gen1 remediation (T-053 fail-closed checks, T-054 bounded agents view, T-055 views-c target-size
  and project freshness-note fixes); T-058 — final evidence reconciliation after W4 gen2 remediation
  (T-057 write-isolation guard, worker-flake fix, process-scoped bytecode cleanup and child-env
  allowlist; T-058 fresh verification and consistent timing/counts)
- **Project:** `20261230-phase-2-phase-3-autonomous-orche`
- **Date:** 2026-12-31
- **Owner:** `integration-engineer` (evidence refresh; check implementations owned by T-022B/T-053/T-055/T-057)
- **Owned artifact:** `dashboard/evidence/phase2-accessibility.md` (T-056/T-058; T-022B also owned
  `dashboard/tests/phase2_accessibility_checks.py` before T-053 remediation)
- **Overall classification:** **VERIFIED — ZERO DOCUMENTED TARGET-SIZE GAPS.** Fresh T-058
  verification passes: accessibility checks report **475 passed, 0 failed, 0 gaps, 0 skipped** via
  `test_phase2_accessibility` (11 tests) and `phase2_accessibility_checks` (8 tests), including real
  Chromium checks in desktop, 200%-zoom and 320px reflow modes after the T-055 `.view-link` fix; the
  full Python suite is **398 tests in 166.816s / OK** and Node wrappers are **121 pass / 0 fail**
  (`duration_ms 1089.288342`). Remaining Q-002 tooling limitations and non-blocking Low advisories
  are documented honestly below.

Requirements covered: FR-017, NFR-005, NFR-011, US-009, US-011, US-014 (plus FR-015/FR-016 shell
and live-update accessibility evidence).

---

## 1. Environment and tooling (Q-001 / Q-002)

Read-only environment facts collected by `dashboard/tests/preflight.py` through
`collect_preflight()` (the direct CLI was rejected by the restricted shell, see §3; the same probe
is executed by the accessibility checks and `PreflightTests`):

| Tool | Result |
| --- | --- |
| Python | 3.13.5 (Linux 6.12.116+deb13-amd64, x86_64) |
| Node.js | v24.24.0 (`node:test` available; Q-001 answered) |
| Browsers | Chromium 156.0.8078.159, Firefox 153.9.0esr (preinstalled; no installs) |
| Accessibility scanners | none: `axe`, `pa11y` binaries absent; Python `playwright` / `axe_selenium_python` absent |
| Network / installs / writes | preposition: `network_used=false`, `installs_performed=false`, `writes_performed=false`, `read_only=true` |

**Q-002 status:** **ANSWERED — partial tool availability.** Preinstalled Chromium and Firefox are
detected, while accessibility scanners (axe/pa11y/Playwright) are absent. Per Q-002/plan rules
nothing was installed. We drove the preinstalled **Chromium headless** browser through its
loopback DevTools Protocol (CDP) WebSocket from stdlib Python over a temporary isolated dashboard
server to perform real served-shell checks. **No axe-core/pa11y automated WCAG rule scan was
available**, so the evidence combines (a) scripted real-browser DOM/computed-style/keyboard/
reflow/contrast checks, (b) static source/CSS checks, (c) the Phase 2 Node wrapper suite (121
tests), and (d) the documented checklist in §§6–7. Firefox was not driven; no human
visual/screen-reader session was performed. These are explicit limitations, not hidden gaps.

---

## 2. Methodology and fail-on-gap behavior

`dashboard/tests/phase2_accessibility_checks.py` is a stdlib-only executable unittest/standalone
module, now fail-closed (T-053), and `dashboard/tests/test_phase2_accessibility.py` is the
discovered unittest wrapper so the canonical full-suite command includes all accessibility tests.
It performs:

1. **Static shell/phase-2 checks** over `dashboard/static/index.html`, all six CSS files, core JS
   modules, all eight Phase 2 view modules, all eight frontend case modules and the eight Node
   wrappers:
   - no inline script/style/event handlers, no external URLs/resources, no unsafe DOM sinks or
     unsafe element creation;
   - semantic landmarks (`header`, `main#main-content`, `nav`s, `aside`, `footer`), heading
     structure, skip link first and linked to `#main-content`;
   - labelled controls/landmarks/regions, `aria-current="page"` on project switcher/project
     tabs/breadcrumb;
   - aria-live shell region (`role=status`, `aria-live=polite`, `aria-atomic=true`, visually
     hidden), queue coalescing/throttling/initial suppression, Activity routing through the shell
     queue with no duplicate banner/live region;
   - CSS focus-visible outlines, `prefers-reduced-motion` guards, `--target-min: 24px` and
     target-size rules for shell and Phase 2 controls (including `.views-c .view-link`, see
     §4.1/§8.3), 1024/768/480/320 breakpoints, `min-width:0`, `overflow-wrap:anywhere`, internal
     scroll containers;
   - WCAG contrast calculation for all base text/status/freshness/gate/context/connection color
     token pairs (>=4.5:1 text, >=3:1 focus non-text);
   - shared status legend keys/groups/tone/icon/text/description and all nine freshness states;
   - freshness surfaces state + reason + last-evidence/summary timestamp + icon + ARIA +
     ACTIVE-not-liveness limitation; contextual VERIFIED dispatch-level, derived-authority/gate,
     lightweight, protocol-parentage, activity and derived-document limitations;
   - documents reader heading offset/clamp hierarchy and non-heading content label;
   - read-only/no-mutation-control boundary (no forms/inputs/selects/textareas, no submit/mutating
     methods, no mutation action labels, only labelled `type=button` retry/refetch/filter/select
     controls);
   - regression assertions against the W3 and W4 UX/accessibility findings.
2. **Preflight/Q-001/Q-002 probe** plus restricted browser-harness availability check.
3. **Phase 2 frontend Node wrapper execution** (`node --test` on all eight
   `dashboard/tests/frontend/node/*.test.mjs` wrappers).
4. **Served-shell real-browser verification** using the preinstalled Chromium headless binary and
   CDP:
   - a temporary healthy fixture is built with `dashboard.tests.fixtures.build_healthy_root` in a
     temp directory;
   - `dashboard/static` is copied to a temp directory; the temp copy of `index.html` appends a
     same-origin test harness module (repository files are untouched);
   - the real dashboard server (`dashboard.http.create_server` with temp `data_root`/
     `static_root`) serves the loopback same-origin API/static assets;
   - Chromium runs with `--no-proxy-server --host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE
     127.0.0.1`, emulated viewports and CDP:
     - **desktop:** 1280x900, DPR 1 (`innerWidth=1280`, `clientWidth=1265`)
     - **200%-zoom equivalent:** 640x450, DPR 2 (`innerWidth=640`, `clientWidth=625`) — 1280x900
       screen at 200% zoom
     - **320px reflow:** 320x800, DPR 1 (`innerWidth=320`, `clientWidth=305`)
   - each mode inspects the shell, projects overview, project overview, health, model-lock,
     agents, delegations, activity and documents screens (including selecting and reading
     `IDEA.md`); resources are asserted same-origin (18 resource entries, 0 foreign; no external
     script/link/img elements);
   - desktop mode additionally executes a real **keyboard-only walkthrough** via CDP
     `Input.dispatchKeyEvent` (Tab, Shift+Tab, Enter) across all eight Phase 2 screens.

**Fail-on-gap behavior (T-053):** `CheckCollector.ok` returns `failed == 0 and len(gaps) == 0`;
the summary prints `Phase 2 accessibility checks: PASS` only when both are zero, otherwise `FAIL`;
`main()` returns exit code 1 for any FAIL or GAP. `Phase2AccessibilityChecks` includes
`test_00_no_failures_or_gaps` and every category assertion rejects both `FAIL` and `GAP`; the
former views-c known-gap allowance and browser `a.view-link` GAP conversion were removed.
`test_06_served_shell_browser_checks` requires zero browser FAIL/GAP entries *and*
`browser.served_shell_summary` requires zero failed checks and `fail == 0` in every mode.
`dashboard/tests/test_phase2_accessibility.py` adds
`TestCheckCollectorFailClosed.test_gap_makes_collector_not_ok_and_summary_fail`,
`test_main_exits_nonzero_when_only_gap_present`, and
`test_main_exits_zero_only_when_no_fail_or_gap`, proving a GAP alone fails the collector,
summary and CLI exit status. T-057 added
`phase2_accessibility_checks.Phase2AccessibilityChecks.test_07_bytecode_cleanup_is_process_scoped_and_mtime_gated`
(so the wrapper now has 11 tests and the base module has 8 tests `test_00`..`test_07`). Real-browser
`checkTargetSizes` measures every visible `a[href], button, summary, [tabindex='0']` outside
document Markdown and requires `rect.width >= 23.5` and `rect.height >= 23.5` (effectively >=24 CSS
px) or records FAIL.

No bytecode is intentionally written: `sys.dont_write_bytecode = True` is set and generated
dashboard bytecode files from these processes are removed at exit. T-057 replaced the prior broad
recursive dashboard `__pycache__` deletion in `phase2_accessibility_checks.py` with process-scoped
loaded-module mtime-gated cleanup (`_remove_generated_bytecode_for`; pre-existing bytecode survives,
process-created cache files are removed), and minimized Node/Chromium child environments to an
allowlisted variable set (`_child_process_env`). `test_http_server`, `test_phase2_concurrency`,
`test_phase2_readonly` and `test_phase2_accessibility` use the same process-scoped pattern; older
unmodified W1–W3 modules still carry per-module cleanup helpers recorded as a Low advisory in §8.4.
Directory listings in §3 confirm no `__pycache__`/`.pyc`/`.pyo` remain after the fresh T-058 runs.
The only repository writes by T-058 are the three owned evidence files (plus its required result
JSON).

---

## 3. Commands and actual results

All commands run from `/home/dominik/orchestor` in a restricted shell. The canonical env-prefixed
forms were attempted and **rejected by the shell allowlist before execution**, recorded honestly
below and never claimed as run.

| # | Command | Exit | Result / captured summary |
| --- | --- | --- | --- |
| 1 | `PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s dashboard/tests -t . -v` | rejected | `{"error":{"type":"permission.rejected","message":"Permission denied: shell"}}` (not executed) |
| 2 | `PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest dashboard.tests.test_phase2_accessibility -v` | rejected | `{"error":{"type":"permission.rejected","message":"Permission denied: shell"}}` (not executed) |
| 3 | `PYTHONDONTWRITEBYTECODE=1 python3 -B dashboard/tests/preflight.py` | rejected | `{"error":{"type":"permission.rejected","message":"Permission denied: shell"}}` (not executed) |
| 4 | `python3 dashboard/tests/preflight.py` | rejected | `{"error":{"type":"permission.rejected","message":"Permission denied: shell"}}`; the read-only preflight probe was executed via `preflight.collect_preflight()` inside the allowed test modules instead (see §1) |
| 5 | `python3 -m unittest dashboard.tests.test_fixtures.PreflightTests -v` | **0** | `Ran 3 tests in 0.254s` / `OK`: `test_collect_preflight_structure_and_q_evidence`, `test_preflight_cli_exits_zero_and_writes_nothing`, `test_preflight_source_has_no_write_or_network_operations` |
| 6 | `python3 -m unittest dashboard.tests.test_phase2_accessibility -v` | **0** | `Ran 11 tests in 20.175s` / `OK`; `Phase 2 accessibility checks: PASS (475 passed, 0 failed, 0 gaps, 0 skipped, 475 total)`; includes 3 fail-closed collector/CLI tests + 8 inherited accessibility tests (`test_00`..`test_07`); browser `served_shell_summary`: desktop1280/zoom200_640/reflow320 each `pass=124 fail=0` |
| 7 | `python3 -m unittest dashboard.tests.phase2_accessibility_checks -v` | **0** | `Ran 8 tests in 20.219s` / `OK`; `Phase 2 accessibility checks: PASS (475 passed, 0 failed, 0 gaps, 0 skipped, 475 total)`; zero gaps in static CSS and real-browser target-size checks |
| 8 | `python3 -m unittest discover -s dashboard/tests -t . -v` | **0** | `Ran 398 tests in 166.816s` / `OK`; includes the discovered 11-test `test_phase2_accessibility` wrapper and real-browser checks; `browser.served_shell_summary` each mode `pass=124 fail=0`; full dashboard suite green; full verbatim output preserved in `dashboard/evidence/w4-remediation-verification.md` Appendix A |
| 9 | `node --test dashboard/tests/frontend/node/*.test.mjs` | **0** | `tests 121`, `pass 121`, `fail 0`, `cancelled 0`, `skipped 0`, `todo 0`, `duration_ms 1089.288342`; all eight wrappers (client-core, markdown, shell, sse-client, views-a, views-b, views-c, views-d) pass, including W4 views-a freshness and views-c target-size/spacing/reflow regressions |
| 10 | `ls -la dashboard dashboard/tests dashboard/tests/frontend dashboard/tests/frontend/cases dashboard/tests/frontend/node dashboard/tests/fixtures dashboard/static dashboard/static/css dashboard/static/js dashboard/static/js/views dashboard/evidence` | **0** | Only expected source/test/evidence files listed; no `__pycache__`, `.pyc`, `.pyo` or temporary artifacts remain under `dashboard/`; the three owned deliverables exist |
| 11 | `python3 -m unittest dashboard.tests.test_phase2_concurrency dashboard.tests.test_phase2_readonly dashboard.tests.test_http_server` (3 repeated stress runs; run 1 with `-v`) | **0** | `Ran 45 tests in 14.207s` / `OK`; `Ran 45 tests in 14.162s` / `OK`; `Ran 45 tests in 13.981s` / `OK` |
| 12 | `python3 -m unittest` with `test_slow_header_body_idle_and_nonreading_sse_timeout_evict_threads_return` repeated 20× | **0** | `Ran 20 tests in 21.329s` / `OK` (no intermittent baseline_workers failure after T-057 bounded `wait_until`) |

Note: in T-058 the canonical `PYTHONDONTWRITEBYTECODE=1 python3 -B ...`,
`PYTHONDONTWRITEBYTECODE=1 python3 ...` and `python3 -B ...` forms were each attempted and rejected
before execution with `{"error":{"type":"permission.rejected","message":"Permission denied: shell"}}`;
none is claimed as run. The plain `python3 -m unittest ...` and `node --test ...` commands were used
as the documented restricted-shell fallback, and directory listings confirm no bytecode artifacts
remain.

### Reproduced script output summary (command #6)

```text
test_gap_makes_collector_not_ok_and_summary_fail ... ok
test_main_exits_nonzero_when_only_gap_present ... ok
test_main_exits_zero_only_when_no_fail_or_gap ... ok
test_00_no_failures_or_gaps ... ok
test_01_static_shell_and_assets ... ok
test_02_css_and_contrast ... ok
test_03_freshness_limitations_and_documents ... ok
test_04_preflight_q001_q002 ... ok
test_05_node_wrappers_executed ... ok
test_06_served_shell_browser_checks ... ok
test_07_bytecode_cleanup_is_process_scoped_and_mtime_gated ... ok
----------------------------------------------------------------------
Ran 11 tests in 20.175s

OK
Phase 2 accessibility checks: PASS (475 passed, 0 failed, 0 gaps, 0 skipped, 475 total)
[PASS] css.target_min_token: --target-min: 24px
[PASS] css.target_size_24px:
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
```

---

## 4. Automated static and Node case results

### 4.1 Static checks (all pass, zero gaps)

- **Shell HTML/semantics:** `<!doctype html>`, `lang="en"`, viewport meta, same-origin CSS/JS only,
  one empty module script, landmarks (`header`/`banner`, `main#main-content tabindex=-1`,
  project-switcher/breadcrumb/project-views `nav`s with accessible names, `aside`, `footer`),
  `h1` + `h2`, skip link first (`class="skip-link" href="#main-content"`), persistent
  read-only/localhost badges, persistent visually-hidden `#shell-live-region` (`role=status`,
  `aria-live=polite`, `aria-atomic=true`), initial neutral idle connection state with hidden
  banner, no form/button/submit/action controls, no inline script/style/event handlers or
  external URLs.
- **Shared status legend:** all 5 groups and 28 legend key/group pairs present in `index.html`
  (9 freshness, 6 task, 4 gate, 4 context, 5 connection), each item has an icon + text label +
  description; descriptions include “not live liveness”, “not provider-side attestation”,
  “orchestration/orchctl.py”, read-only/limitation copy; `app.mjs` exposes shared `STATUS_LEGEND`,
  `renderStatusLegend`, `renderStatusBadge` with icon + label + aria-label; all nine freshness
  states in `format.mjs`/`FRESHNESS_META`.
- **No inline/external/unsafe sinks:** production HTML/CSS/JS contain no inline script/style/
  event-handler attributes, no external URLs/resource loading, no `@import`/`@font-face`/`url()`
  in CSS, no `innerHTML`/`outerHTML`/`insertAdjacentHTML`/`document.write`/`eval`/`new Function`,
  no unsafe element creation; `dom.mjs` blocks style/event attributes, script/iframe/style tags,
  dangerous URL schemes and uses textContent; test cases contain only inert malicious-link
  payloads and no external script/fetch/import loading.
- **Labels and navigation:** all four navs/tabs/regions have accessible names; Phase 2 views
  render heading h2 per root with `aria-labelledby`; all views use native links/buttons/summary
  controls; controls created through the three labelled `type="button"` helpers
  (`createRetryButton`/`createRetryAction`/`createControlButton`); project switcher, project-scoped
  tabs and breadcrumb set `aria-current="page"`; CSS styles `[aria-current="page"]`; routes cover
  all eight views; no `tabindex` > 0.
- **CSS accessibility:** `--target-min: 24px`; `:focus-visible` 3px solid focus outline in
  base/layout/views CSS; `prefers-reduced-motion: no-preference`/`reduce` guards with
  animations/transitions disabled or 0.01ms; target-size rules pass for every required selector in
  `_check_css` `target_rules`, **including `views-c:.view-link`** (T-055 fix): `.views-c .view-link`
  is `display: inline-flex; align-items: center; min-width: var(--target-min); min-height:
  var(--target-min); max-width: 100%; padding: var(--space-1) var(--space-2); border: 1px solid
  var(--color-border); border-radius: var(--radius-sm); background-color: var(--color-surface);
  overflow-wrap: anywhere; text-align: left;` with `:hover` and `[aria-current="page"]` styling,
  `.vc-links .link-list` `display:flex; flex-direction:column; gap: var(--space-2)`,
  `.vc-links .link-item` `min-width:0`, and `width:100%` related-view links at <=480px/320px;
  `css.target_size_24px` check passes with empty missing-target detail; 1024/768/480/320
  breakpoints, `min-width:0`, `overflow-wrap:anywhere`, internal overflow-x/overflow scroll for
  the agents table and document/Markdown content.
- **Contrast (static token math):** minimum text token contrast **5.23:1** (>=4.5:1) across base
  text/muted/link/read-only/localhost and all 20 status/freshness/gate/context/connection tones +
  white-on-accent active tab; focus outline non-text contrast **6.41:1** on bg, **6.70:1** on
  surface, **6.12:1** on surface-alt (>=3:1).
- **No mutation controls:** no form/input/select/textarea/submit in HTML/CSS/JS, no mutating HTTP
  methods, no mutation action labels (approve/deny/start/stop/delete/submit/abort/replan/block/
  unblock/grant/migrate), only read-only retry/refetch/filter/page-size/load-more/select-document
  controls; no control API paths or storage/cookie usage; no `orchctl` invocation in the
  frontend.
- **Freshness surfaces:** `format.mjs` defines all 9 states with icon/label/tone/description,
  reason labels, `Last evidence:`/`No evidence timestamp`, aria labels containing
  state+reason+evidence+limitation, `ACTIVE_NOT_LIVENESS_LIMITATION`, `VERIFIED_LIMITATION`,
  `DERIVED_AUTHORITY_LIMITATION`; `app.renderFreshnessSurface` and shared rows/blocks render
  state+reason+evidence+icon+ARIA+limitation; projects overview/detail, health, and agents
  surfaces use shared helpers; `Summary evaluated at:` wording and zero-count timestamp omission
  present in shared rows and in the T-055-corrected `project.mjs` local freshness note; freshness
  limitation adjacent to rows; UI icons are non-color cues (`role="img"` + `aria-label`,
  decorative icons `aria-hidden`).
- **Contextual limitations:** project/view sources contain verified dispatch-level,
  active-not-liveness, derived authority/orchctl gate, lightweight, protocol parentage, activity
  “not a second event store”, and derived-document labels; all are visible in the tested views
  (§7).
- **Documents hierarchy:** `DOCUMENT_READER_HEADING_OFFSET = 3`, reader title h4, “Document
  content” as non-heading `<p>`, markdown `headingOffset` clamped to h6; views-d/Node cases verify
  monotonic levels without h1–h3.
- **Regression case coverage:** shell/router cases cover skip-link/fragment hashing and route
  preservation, connection state/banner transitions, shell live-region suppression/coalescing,
  aria-current navigation; views-a cases cover “Summary evaluated at:”, “No evidence timestamp”,
  freshness limitation adjacency, ARIA, and the corrected `project.mjs` freshness note; views-b
  cases cover dispatch-level VERIFIED/protocol limitations and bounded lazy agents disclosures;
  views-c cases cover shell queue/no duplicate banner/live region, caps, `.view-link` >=24px
  targets/spacing/focus/reflow and documents reader heading/XSS; views-d cases + wrapper cover
  document reader heading hierarchy/revision and projects shell reuse; all eight Node wrappers
  present and executed.

### 4.2 Frontend Node wrapper execution

Command: `node --test dashboard/tests/frontend/node/*.test.mjs` → exit 0, **121 passed / 0 failed**
(`duration_ms 1089.288342`), across all eight wrapper suites:

- client-core, markdown (heading-offset/clamping, adversarial long-input, XSS URL/scheme cases),
  shell (skip-link routing, connection banner states, shell live region, nav aria-current,
  freshness surface, no-mutation static scan), sse-client, views-a (freshness summary
  wording/zero-count omission/limitation adjacency, safe retry controls, **project freshness note
  uses shared Summary evaluated at wording and limitation**), views-b (verified/limitations/
  freshness/redaction, bounded lazy 580-task-surface expansion case), views-c (activity shell
  queue/no duplicate banner-live region, activity caps/incremental DOM, documents heading/XSS,
  **views-c.css keeps >=24px related-view link targets with spacing**, **related-view links
  enforce >=24px targets, spacing, focus and reflow contract**), views-d (document reader
  monotonic heading hierarchy/revision integration and projects single-fetch shell reuse).
- The accessibility script itself also executes the Node wrapper suite through `subprocess` (same
  121/121 result, `duration_ms 1089.288342`) and records pass/fail counts.
- Referenced T-054 default-mode performance evidence (`phase2-performance.md`): `agents_view_render_300_tasks`
  p95 **23.115 ms** (n=20, mean 14.928, max 23.433), max initial DOM **653 nodes** (cap 3,000),
  29 collapsed disclosures, 0 initial usage cards, >=20 samples per budget metric, configured/harness/default
  SSE polling interval 2,000 ms; T-058 did not rerun the standalone benchmark and `test_phase2_performance`
  (10 tests) passed inside the 398-test full suite.

### 4.3 Full Python suite and cleanup

- `python3 -m unittest discover -s dashboard/tests -t . -v` → **Ran 398 tests in 166.816s / OK**
  (exit 0); includes all backend/API/security/freshness/gates/redaction/SSE/harness/performance
  suites plus the discovered 11-test `test_phase2_accessibility` wrapper (which runs this
  module's 475 checks and real Chromium checks). The complete verbatim captured run is preserved in
  `dashboard/evidence/w4-remediation-verification.md` Appendix A; the prior T-056 389-test /
  165.943s / 165.977s figures are superseded.
- `python3 -m unittest dashboard.tests.test_phase2_accessibility -v` → **Ran 11 tests in
  20.175s / OK**; `python3 -m unittest dashboard.tests.phase2_accessibility_checks -v` → **Ran 8
  tests in 20.219s / OK**; both print `PASS (475 passed, 0 failed, 0 gaps, 0 skipped, 475 total)`.
- Repeated targeted concurrency/readonly/http_server stress runs: `Ran 45 tests in 14.207s / OK`,
  `Ran 45 tests in 14.162s / OK`, `Ran 45 tests in 13.981s / OK`; repeated slow-client test ×20:
  `Ran 20 tests in 21.329s / OK`. Fresh stress evidence is recorded verbatim in
  `dashboard/evidence/w4-remediation-verification.md` §3.3–§3.4.
- Test modules set `sys.dont_write_bytecode = True`; T-057 hardened the owned modules to
  process-scoped loaded-module mtime-gated cleanup (preserving pre-existing bytecode and removing
  only process-created cache files) and `test_http_server`/`test_activity_documents` atexit cleanup
  runs in the full suite; the final `ls` verification confirms clean state (no
  `__pycache__`/`.pyc`/`.pyo`).

---

## 5. Served-shell real-browser verification (preinstalled Chromium, CDP)

The browser checks ran against the **real** dashboard HTTP server and **real** shell/view JS/CSS
with a temporary healthy fixture; no repository static file was altered. The temporary copied
`index.html` only appended the same-origin harness module, and the temp server logs were captured
to an in-memory stream. No external requests occurred (`resources.same_origin`: 18 local resource
entries, 0 foreign; no external script/link/img elements) and all temp profiles/fixtures were
removed.

### 5.1 Viewports and overall browser check counts

| Mode | Emulated viewport | Actual reported | Checks |
| --- | --- | --- | --- |
| `desktop1280` | 1280x900, DPR 1 | `innerWidth=1280`, `clientWidth=1265`, DPR 1 | 124 harness assertions passed, 0 failed; plus 33 real keyboard walkthrough assertions (separate `browser.desktop1280.keyboard.*` checks) |
| `zoom200_640` (200% zoom of 1280x900) | 640x450, DPR 2 | `innerWidth=640`, `clientWidth=625`, DPR 2 | 124 harness assertions passed, 0 failed |
| `reflow320` | 320x800, DPR 1 | `innerWidth=320`, `clientWidth=305`, DPR 1 | 124 harness assertions passed, 0 failed |

`browser.served_shell_summary`: `[{"fail": 0, "name": "desktop1280", "pass": 124,
"viewport": "1280x900@1.0"}, {"fail": 0, "name": "zoom200_640", "pass": 124,
"viewport": "640x450@2.0"}, {"fail": 0, "name": "reflow320", "pass": 124,
"viewport": "320x800@1.0"}]`. All non-gap assertions pass; there are zero GAP entries after
T-055. User agent: `HeadlessChrome/156.0.0.0` on Linux x86_64.

### 5.2 Verified served-shell results

- **Landmarks/headings:** on the shell and each of the eight Phase 2 screens: `header.app-header`,
  `main#main-content[tabindex=-1]`, project-switcher `nav`, breadcrumb `nav`, `nav#project-tabs`
  (“Project views”), footer, skip link; every view root is an accessible section
  (`aria-labelledby` target exists and has text); document has exactly one `h1`; each view root
  starts at `h2`; no heading-level skips; all navs/regions labelled; all visible links/buttons
  have accessible names.
- **Skip-link routing:** in all three modes on `#/projects/fixture-project/overview`:
  - skip link is first Tab stop; focused skip link is visible (`top=8px`, `height=44px`, transform
    `matrix(1,0,0,1,0,8)`) with `:focus-visible` outline `solid 3px`;
  - real mouse click focuses `main#main-content` (`active=main#main-content.app-main`) and
    preserves hash/route/current view;
  - real Enter key on focused skip link (keyboard walkthrough) also focuses `main#main-content`
    and preserves `#/projects/fixture-project/overview`;
  - direct fragment hashes `#main-content` and `#section-note` are ignored by the router: route
    remains `#/projects/fixture-project/overview`, view remains mounted, no “Unknown route”/error
    state.
- **Connection banner states:** initial state is truthful idle (`status=idle`, banner hidden, icon
  has aria-hidden and non-empty glyph). Transitions in all modes:
  - `connected`: status connected, banner hidden, empty banner text, no stale warning;
  - `reconnecting`: status reconnecting, banner visible with “Live updates are reconnecting.
    Displayed data may be stale until the connection is restored.”;
  - `polling`: status polling, banner visible with exact “Live stream unavailable; polling for
    updates automatically.” (no stale/Reconnect overclaim);
  - `disconnected`: status disconnected, banner visible containing disconnected + stale +
    reconnect text;
  - `idle`: banner hidden again with empty banner text.
  - Activity view in shell mode renders **no** duplicate connection banner
    (`[data-role=activity-connection-banner]` count 0) and **no** duplicate view live region
    (`[data-role=activity-live-region]` count 0).
- **Shell aria-live announcements:** `#shell-live-region` persists with `role=status`,
  `aria-live=polite`, `aria-atomic=true`, `visually-hidden`; initial load leaves it empty (initial
  suppression); a `handleStateChanged` refresh produced a single shell announcement
  `"Dashboard updated: activity."` in the live region with queue snapshot `dropped=0`,
  `maxQueue=4`, `minIntervalMs=1000`, `lastText="Dashboard updated: activity."`; Activity routes
  through the shell queue and renders no duplicate live region/banner.
- **Focus-visible:** skip link, “Refetch health” button and document selection button all matched
  `:focus-visible` with computed `outline=solid/3px` in all modes; global focus outline non-text
  contrast 6.41–6.70:1.
- **Contrast:** 81 computed foreground/effective-background samples per mode (body, eyebrow,
  limitation note, project link, active tab, read-only/localhost badges, all 28 legend items +
  descriptions, status badges, buttons): minimum **5.23:1**, failures 0 in all modes; focus
  outline contrast 6.41/6.70/6.12:1 on bg/surface/surface-alt (>=3:1).
- **Documents heading hierarchy:** in all modes, after selecting an allowlisted document and
  loading the reader:
  - reader title and content headings rendered as `h4,h4` (title h4 + Markdown content h4) and
    content headings `h4`; all reader headings are h4+, monotonic non-decreasing with at most +1
    step; “Document content” is a `<p>`, not a heading; document page outline (h1 -> h2 -> h3 ->
    h4...) has no skips;
  - content region is `role=region`, `aria-labelledby` points to the h4 reader heading,
    `tabindex=0`; derived limitation and `Project revision:` are visible; reader contains no
    script/iframe/object/embed/img/link elements; no external resources.
  - Deeper h1–h4 mapping/clamping (`[4,4,5,6,6]` reader headings / `[4,5,6,6]` content headings)
    is covered by the Node views-d wrapper cases (121/121 pass).
- **Freshness surfaces in the real browser:** present in overview (9 rows), projects overview
  (6 rows), health (9 rows), and agents (11 initially rendered bounded rows) in all modes; every
  row exposes `data-freshness-state`, an icon/ARIA badge containing the state, `Reason:`, an
  evidence timestamp/label (`Last evidence:`/`Summary evaluated at:`/`No evidence timestamp`) and
  the ACTIVE-not-liveness limitation; freshness summary sections include the adjacent visible
  limitation. Agents disclosures keep all full agent/task data available on lazy expansion
  (T-054).
- **Target sizes (zero gaps after T-055):** every visible control measured >=24 CSS px
  (`rect.width/height >= 23.5`) in all three modes: shell 21, overview 21, projects overview 6,
  health 15, model-lock 17, agents 47 (including bounded disclosure summaries), delegations 20,
  **activity 33**, **documents 53**, **documents reader 54**. The prior `.views-c .view-link`
  ~19px gap is resolved: Activity and Documents related-view links now measure >=24px high and
  wide in desktop, 200%-zoom and 320px modes (included in the 33/53 counts; each activity/
  documents view has 4 related-view links).

---

## 6. Keyboard-only walkthrough

**Method:** real CDP `Input.dispatchKeyEvent` Tab/Shift+Tab/Enter at desktop 1280x900 against the
served shell for every Phase 2 screen, with `Emulation.setFocusEmulationEnabled(true)`. For each
screen focus was reset to the document start, then Tab was pressed repeatedly; the active element
descriptor was recorded. No synthetic JS focus shortcuts were used for the traversal itself. In
addition, source/DOM inspection verified native controls, no positive tabindex, and no custom
focus-trap code. 33 real keyboard assertions pass in total.

**Global results (all 8 screens):**
- First Tab always focuses the visible skip link `a.skip-link` (“Skip to main content”).
- Real Enter on the focused skip link focuses `main#main-content` and preserves route/hash.
- Shift+Tab reverses focus order correctly.
- 24 forward Tab presses test per screen reached 7–24 distinct focus states with `max_repeat=0`
  (no focus trap; no repeating stuck element).
- All interactive elements are native `a`/`button`/`summary` or explicit `[tabindex=0]` regions;
  controls have accessible names and 3px `:focus-visible` outlines.

| Screen | Observed keyboard order (first 6 Tab stops; then further distinct stops) | Result / gaps |
| --- | --- | --- |
| Shell (all screens) | skip link → project switcher link(s) → breadcrumb (back to projects, project) → project tabs (Overview, Health, Model lock, Agents, Delegations, Activity, Documents, Workflow) | PASS; persistent skip link, no trap; shell live region announces refresh politely |
| Projects overview | skip link → project switcher → project index link → project card link → “Open project overview” → “View full health (orchctl validation)” | PASS; 7 distinct states, no trap; freshness/lightweight limitations readable; native links |
| Project overview | skip link → project switcher current link → breadcrumb back → project breadcrumb → active Overview tab → Health tab → … view links/retry when present | PASS; 22 distinct states, no trap; focus-visible checked on buttons/skip link |
| Health | skip link → project switcher current link → breadcrumb back → project breadcrumb → Overview tab → Health tab → … “Refetch health” button | PASS; 15 distinct states, no trap; Refetch health focus-visible solid 3px; VERIFIED/ACTIVE limitations present |
| Model lock | skip link → project switcher current link → breadcrumb back → project breadcrumb → Overview tab → Health tab → … | PASS; 18 distinct states, no trap; relational links/controls reachable; limitations present |
| Agents | skip link → project switcher current link → breadcrumb back → project breadcrumb → Overview tab → Health tab → … agent catalog table region (`role=region`, `tabindex=0`, aria-label), bounded `<details>/<summary>` disclosures, view links | PASS; 24 distinct states, no trap; table wrap is keyboard-focusable with label; disclosure summaries native operability |
| Delegations | skip link → project switcher current link → breadcrumb back → project breadcrumb → Overview tab → Health tab → … | PASS; 21 distinct states, no trap; protocol-evidence/verified limitations present |
| Activity | skip link → project switcher current link → breadcrumb back → project breadcrumb → Overview tab → Health tab → … filter/page-size buttons (`aria-pressed`, labels), load-more, related links | PASS; 24 distinct states, no trap; no duplicate connection banner/live region; shell announces refreshes; related-view links now >=24px |
| Documents | skip link → project switcher current link → breadcrumb back → project breadcrumb → Overview tab → Health tab → … document selection buttons, reader/content region (`tabindex=0`), related links | PASS; 24 distinct states, no trap; heading hierarchy monotonic; content region labelled; derived limitation/revision shown; related-view links now >=24px |

**Gaps / limits:** keyboard walkthrough used real Chromium key events and computed focus state; it
did not exercise actual screen-reader speech synthesis, voice control, or Firefox; no manual human
keyboard session beyond these automated CDP events. These limitations are not represented as
covered.

---

## 7. 320px / 200% zoom reflow checklist

Method: same served shell real browser; emulated viewports via CDP
`Emulation.setDeviceMetricsOverride`:
- desktop 1280x900 @ DPR 1 (client width 1265);
- 200% zoom equivalent 640x450 @ DPR 2 (client width 625; equivalent to 1280 physical width at
  200% browser zoom);
- 320px reflow 320x800 @ DPR 1 (client width 305).

All screens were navigated live and checked for page-level horizontal scrolling
(`documentElement.scrollWidth <= clientWidth`, `body.scrollWidth <= clientWidth`, view root width
<= `innerWidth`) plus target size checks.

| Screen | 320px reflow | 200% / 640 CSS px | Notes / gaps |
| --- | --- | --- | --- |
| Shell | PASS (`innerWidth=320`, doc/body scrollWidth=305 = clientWidth) | PASS (`640`, scrollWidth=625) | header/badges wrap; skip link fits; 21 target controls pass |
| Projects overview | PASS | PASS | cards collapse to single column; freshness/limitation content wraps; 6 controls pass |
| Project overview | PASS | PASS | definitions/stat grids collapse; controls wrap; 21 controls pass |
| Health | PASS | PASS | validation/freshness/limitations intact; Refetch health focus-visible; 15 controls pass |
| Model lock | PASS | PASS | tables/records wrap within width; 17 controls pass |
| Agents | PASS | PASS | catalog table scrolls inside labelled `.vb-table-wrap`; page has no horizontal scroll; 47 controls pass (bounded lazy disclosures) |
| Delegations | PASS | PASS | tree indentation/content wrap; 20 controls pass |
| Activity | PASS | PASS | timeline/cards wrap; filters stack at 320; horizontal scroll confined to code/pre where present; related-view links pass >=24px (33 controls checked) |
| Documents | PASS | PASS | document list/content wrap; Markdown pre/table scroll internally; reader heading hierarchy holds; related-view links pass >=24px (53 controls checked; reader 54) |

No loss of content/controls or page-level horizontal scroll was observed in the emulated 320px
and 200%-zoom viewports. `@media` breakpoints 1024/768/480/320 are statically verified. Internal
horizontal scrolling in the agents table and document code/table regions is intentional and
bounded. Hover-only functionality is not used for Phase 2 controls.

---

## 8. Freshness / limitation labels and W3 + W4 regression evidence

### 8.1 Freshness and contextual limitation evidence

- **Nine freshness states**: ACTIVE, WAITING, IDLE, COMPLETED, FAILED, BLOCKED, REVIEWING, STALE,
  UNKNOWN — shared `format.mjs` metadata with distinct icon/label/tone; legend in
  `index.html`/`app.mjs`; all nine states render with reason + last-evidence/[summary] timestamp +
  aria + ACTIVE-not-liveness limitation; shared `Summary evaluated at:` wording for aggregate
  summary timestamps and zero-count timestamp omission (T-052 F-219; T-055 corrected project.mjs
  local note) verified in static checks, views-a Node cases and browser freshness rows (overview
  9, projects 6, health 9, agents 11 initial bounded rows with full data on expansion).
- **ACTIVE is not liveness**: `ACTIVE means fresh evidence within the active time window, not
  proven process liveness. IN_PROGRESS alone never implies ACTIVE.` appears in shared limitation
  constant, legend/footer, summary limitation adjacent to rows, freshness row ARIA labels, and is
  visible in every view that renders freshness (overview/projects/health/agents).
- **VERIFIED is dispatch-level**: `VERIFIED means OpenCode dispatch/runtime metadata matched the
  lock, not provider-side attestation.` appears in project overview, health, model-lock, agents
  and delegations surfaces and legend; Node views-b/health/project cases assert it.
- **Derived/gate authority**: `Derived view; authoritative lifecycle and gate enforcement remain
  in orchestration/orchctl.py.` appears in shared limitation constant, legend/footer, project/
  health error/limitation surfaces; activity limitation states SSE is not a second event store;
  documents show derived/not-authoritative labels and canonical state.json authority; delegations
  show protocol-recorded parentage limitation.
- **No hidden limitations:** browser page text includes contextual limitation strings in each
  view; static checks assert source usage; legend/footer contain the read-only/local-only/derived/
  freshness/VERIFIED limitations.

### 8.2 W3 UX review regression findings (`REVIEWS/execution/ux-ui-review-W3-gen2.json`)

| W3 finding | Regression evidence | Status |
| --- | --- | --- |
| **F-213** skip-link/Markdown fragment routing must not become `unknown_route` | Node `shell`/`router` cases pass (121/121); real browser click + Enter skip link focuses `main#main-content`, preserves route; `#main-content`/`#section-note` hashes ignored; no Unknown route | **PASS** |
| **F-214/F-218** truthful connection lifecycle/banners, neutral idle, distinct polling fallback, Activity no duplicate banner/live region | Node shell/app/activity cases pass; real browser verified initial hidden idle, connected hidden, reconnecting visible, polling exact message without stale/Reconnect, disconnected visible stale, idle hidden; Activity duplicate banner/live-region counts 0; Activity→Documents navigation idle truthful in Node | **PASS** |
| **F-215** documents shell revision context / 'unavailable' only when truly absent | Node views-d cases pass (revision in metadata/footer, refetch update, missing-revision 'unavailable', shell reuse); real browser reader shows `Project revision:` + derived limitation and reader metadata | **PASS** |
| **F-216** documents heading hierarchy monotonic below reader, no h1–h3 in Markdown | Node views-d cases pass (`[4,4,5,6,6]`/`[4,5,6,6]`); real browser reader `h4,h4` + content `h4`, no skips, `Document content` non-heading `<p>`, content region labelled by h4; static offset 3 + clamp h6 verified | **PASS** |
| **F-217** persistent shell live region, polite/coalesced/throttled announcements, initial suppression | Node shell/activity cases pass (suppression/coalescing/dropped=0/connection once); real browser live region attributes `role=status/aria-live=polite/aria-atomic=true/visually-hidden`, initial empty, one refresh announcement, queue dropped=0; Activity no duplicate view live region | **PASS** |
| **F-219** freshness summary wording/zero-count omission/limitation adjacency | Static + Node views-a/views-d cases and browser freshness rows/adjacent limitations verified; T-055 corrected `project.mjs` local freshness note to the shared `Summary evaluated at:`/`updated_at`/zero-count-omission wording, asserted by `views-a` Node cases and `views-a: project freshness note uses shared Summary evaluated at wording and limitation` | **PASS** |
| Low advisory from W3 UX review: redundant live semantics on `#connection-status`/`#connection-banner` (both carry role=status/aria-live=polite alongside `#shell-live-region`) | Source still shows both; browser verified one shell live region channel (`#shell-live-region`) with working announcements, but connection status/banner still have live semantics. Not a blocking finding; **open Low advisory** for future cleanup | **Open Low advisory** |
| W3 UX review noted no real-browser evidence | This document supplies served-shell Chromium evidence for skip-link routing, connection banners, heading hierarchy, landmarks/headings, focus-visible, 320/200% reflow, target sizes, shell aria-live, contrast and real keyboard walkthrough | **Addressed here** (with tooling limitations in §1/§9) |

### 8.3 W4 review findings and remediation evidence

| W4 gen1 finding | Remediation and fresh evidence | Status |
| --- | --- | --- |
| **ux-ui W4-gen1 Mid** — NFR-005 target size: `views-c.css` `.view-link` ~19px high in Activity/Documents | T-055 added `.views-c .view-link` >=24px rule + spacing/hover/aria-current/reflow rules and CSS-parser regression cases; T-053 removed known-gap allowance and made collector fail-closed; fresh T-058 runs report 475 passed / 0 failed / **0 gaps**, real Chromium activity 33 / documents 53 / reader 54 target checks pass in all three modes; Node `views-c` target-size/spacing/reflow test passes | **RESOLVED** |
| **ux-ui W4-gen1 Low / testing W4-gen1 Low** — accessibility harness treated known gap as non-failing | T-053 `CheckCollector.ok` requires zero gaps; `main()` exits 1 on any GAP; `test_00_no_failures_or_gaps`; `TestCheckCollectorFailClosed` 3 tests; CSS/browser GAP allowances removed; `test_06` rejects GAP; zero gaps observed | **RESOLVED** |
| **ux-ui W4-gen1 Low** — `project.mjs` stale freshness note wording | T-055 updated `project.mjs` to shared “Summary evaluated at”/`updated_at`/zero-count omission wording; `views-a.test.mjs` and views-a cases assert it; Node 121/121 pass | **RESOLVED** |
| **testing W4-gen1 Low** — accessibility module excluded from canonical discovery | T-053 added discovered `dashboard/tests/test_phase2_accessibility.py` (now 11 tests incl. T-057 `test_07`); full suite now **398 tests** and includes the 475 accessibility checks + real-browser checks | **RESOLVED** |
| **ux-ui W4-gen1 Low** — verification limitations (no axe/pa11y/Playwright, Firefox not driven, no human screen-reader) | Remains an explicit Q-002 tooling limitation; no installs/network performed; Chromium CDP checks are the executed real-browser evidence; carry to W7 T-031/final verification | **Open tooling limitation** |
| **ux-ui W4-gen1 Low** — duplicate live semantics on `#connection-status`/`#connection-banner` | Unowned `index.html`/`app.mjs`; unchanged; `#shell-live-region` is the verified polite announcement channel; open Low advisory | **Open Low advisory** |
| **testing W4-gen2 Mid** — write-isolation coverage weakened to a fixed 7-file snapshot | T-057 added `RepositoryWriteGuard` (process-wide audit hook blocking/recording write-capable operations targeting the real repository outside temp roots, with lexical `.autonomous`/`.opencode` checks), guard self-tests in concurrency/http/readonly, `fingerprint_tree()` REFUSES `REPO_ROOT`/under/containing roots, broadened snapshot spies and allowlist negative self-tests; fresh 3×45-test stress runs + slow-client ×20 + 398-test full suite all pass | **RESOLVED** |
| **testing W4-gen2 Mid** — intermittent `baseline_workers` worker-thread timing flake | T-057 replaced immediate equality with bounded `wait_until(..., timeout=3.0)` for baseline and poller teardown; fresh stress evidence: 3 combined runs `Ran 45 tests` each `OK` (14.207s/14.162s/13.981s), slow-client ×20 `Ran 20 tests in 21.329s`, full suite 398/398 `OK` with no baseline failure | **RESOLVED** |
| **testing/code/ux-ui W4-gen2 Low** — timing mismatch/paraphrased outputs/stray typo | T-058 reran verification: full suite **398 tests in 166.816s**, wrapper **11 tests in 20.175s**, module **8 tests in 20.219s**, Node **121 pass duration_ms 1089.288342**, Preflight **3 tests in 0.254s**; full verbatim full-suite stdout in `w4-remediation-verification.md` Appendix A; fixed `links/buttons/N summary` typo and reconciled all references | **RESOLVED** |
| **security W4-gen2 Low** — overbroad "no real `.opencode` read" read-boundary wording | T-058 corrected acceptance evidence: no real `.runtime-token`, secret/`.env`/key or real `.autonomous` project state content is read/stat'ed/modified; the shared T-006 fixture builder reads/copies only non-secret source (`orchestration/*`, `.opencode/agents/*.md`, `.opencode/plugins/model-lock.ts`, `opencode.json`) read-only into temporary roots and writes synthetic tokens there | **RESOLVED** |
| **security W4-gen2 Low** — broad accessibility bytecode cleanup and workspace bytecode | T-057 replaced recursive `__pycache__` deletion with process-scoped loaded-module mtime-gated cleanup (`_remove_generated_bytecode_for`, `test_07`); fresh T-058 directory listings show no `__pycache__`/`.pyc`/`.pyo` under `dashboard/` | **RESOLVED** |
| **security W4-gen2 Low** — Chromium/Node child environment | T-057 added minimal allowlisted `_child_process_env` for accessibility Node/Chromium children; owned accessibility harness fixed. Unowned `phase2_perf_bench.py` Node harness sanitized-env Low remains open | **PARTIAL — owned fixed; unowned Low remains** |
| **ux-ui/perf W4-gen2 Lows** — duplicate connection live semantics; real-browser agents disclosure expansion not exercised; disclosure state/focus reset on refresh; per-expansion agents DOM unbounded; Node fake-DOM timings; performance test-gate miss leniency; benchmark limitations wording; contract parser free-text | Unchanged/unowned by T-058; honest remaining Low advisories recorded in §8.4 and acceptance §5; carry to W7/final | **Open Low advisories** |

### 8.4 Remaining tooling limitations and Low advisories

- **Tooling (Q-002):** no axe-core/pa11y/Playwright installed, so no third-party automated WCAG
  rule-engine scan; Chromium only (Firefox preinstalled but not driven); no human
  screen-reader/visual/screenshot/manual physical-keyboard session (keyboard walkthrough is
  automated CDP real key events); contrast is computed CSS color math, not an axe scan; the real
  browser exercises agents only in collapsed/initial state (expansion verified by Node fake-DOM
  cases); frontend performance uses Node fake DOM, not real layout/paint; `python3
  dashboard/tests/preflight.py` and env-prefixed/`python3 -B` commands were rejected by the
  restricted shell in T-058, so preflight data was obtained from the read-only module probe and
  plain unittest commands were used with verified bytecode-free cleanup.
- **Remaining open Low advisories (non-blocking, unowned by T-058):**
  - Redundant live semantics on `#connection-status`/`#connection-banner` alongside
    `#shell-live-region` (potential duplicate AT announcement; unowned `index.html`/`app.mjs`).
  - Agents lazy disclosure refresh resets expanded/focused state (unowned `agents.mjs`); per-agent
    expansion DOM is unbounded for a single agent with many tasks (performance review Low).
  - Real Chromium does not expand an agents disclosure (Node fake-DOM covers expansion/full data).
  - Older unmodified W1–W3 test modules still carry per-module cleanup helpers, including a broad
    `rglob("__pycache__")` atexit helper in `test_activity_documents.py`; T-057 hardened its owned
    modules to process-scoped cleanup.
  - Performance snapshot spy only instruments `Path.read_bytes`/`os.lstat` (T-054 unowned), the
    `phase2_perf_bench.py` Node harness lacks the sanitized-env helper, and its limitations string
    still understates detected browser availability; contract parameter-cell parser free-text
    handling remains a Low (T-053 unowned).
  - `project.mjs` freshness-note Low is **resolved** by T-055.
- **Phase 3/final availability:** axe/Playwright/Firefox/screen-reader coverage, agents disclosure
  browser expansion and remaining Low cleanup are carried to W7 T-031 / final verification T-035;
  no WCAG conformance beyond the executed checks is claimed.

---

## 9. Limitations and next actions

- **VERIFIED — zero documented target-size gaps:** fresh T-058 runs pass: static, Node
  (121/121, `duration_ms 1089.288342`), full Python suite (**398/398**, `Ran 398 tests in
  166.816s`), module accessibility checks (**8/8**, `Ran 8 tests in 20.219s`), wrapper accessibility
  tests (**11/11**, `Ran 11 tests in 20.175s`), browser (124 pass/0 fail per mode + 33 keyboard
  checks), Preflight (`3/3`), repeated stress (3×45 tests OK; slow-client ×20 OK) and 475/0/0
  accessibility checks; static CSS `.view-link` rule and real-browser target-size checks pass in
  desktop, 200%-zoom and 320px modes; fail-closed collector proves any future GAP fails the
  tests/CLI.
- **Recommended next action:** fresh independent W4 re-review (code/security/performance/ux-ui gen2
  reviews were PASS with Lows; testing gen2 FAIL Mids are remediated by T-057 and T-058 evidence) to
  confirm zero gaps, fail-closed gate, guard/flake fixes and reconciled fresh outputs before Phase 3.
  Carry remaining tooling limitations and non-blocking Lows into W7 T-031/final verification; add
  axe/Playwright/Firefox/screen-reader coverage only if a future environment provides them or
  installation is human-approved (nothing installed here).
- **No writes outside owned paths:** only `dashboard/evidence/phase2-accessibility.md`,
  `dashboard/evidence/phase2-acceptance.md` and `dashboard/evidence/w4-remediation-verification.md`
  (plus the required T-058 result JSON under `.autonomous/.../RESULTS/`) were written; bytecode
  cleanup verified; no repository/static/test source files were modified by T-058.
