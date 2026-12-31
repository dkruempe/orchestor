"""Phase 2 + Phase 3 accessibility static, escaping, and served-browser checks (T-031).

This stdlib-only unittest module extends the Phase 2 accessibility evidence to
the Phase 3 workflow/DAG/table/drawer/review views and the full Phase 2 + Phase 3
keyboard/reflow harness.  It is discovered by the canonical
``python3 -m unittest discover -s dashboard/tests -t .`` command and writes no
repository files (temporary fixtures/servers only).

Covered checks
--------------
* Phase 2 regression confirmation: re-runs the Phase 2 static accessibility
  check categories, verifies the Phase 2 evidence artifact exists and honestly
  records the Q-002 tooling limitations.
* Phase 3 static accessibility assertions: no inline script/style/handlers or
  external URLs/resources, landmarks/headings/skip link, labelled controls,
  polite/coalesced/initial-suppressed aria-live, dialog/drawer aria-modal/
  roles/inert/focus return, discoverable non-display-none interactive table
  alternative with a focusable skip target, focus-visible/reduced-motion/
  >=24px target CSS, non-color cues, freshness state+reason+last-evidence
  surfaces with ACTIVE-not-liveness / VERIFIED / derived limitation labels,
  dependency/serialization/no-false-parallelism legends, workflow 320px/reflow
  CSS, and absence of unsafe HTML sinks in workflow/drawer/review renderers.
* Explicit FR-011 malicious payload/state-field rendering checks for the task
  detail drawer and review/finding surfaces (script tags, event-handler
  attributes, javascript:/data:/vbscript:/file: URLs, raw HTML, iframes) executed
  against the real renderer modules through the existing shared cases, asserting
  inert text, no live dangerous DOM, no dangerous href and no external resource.
* Full Phase 3 frontend Node wrapper suite execution (node --test).
* Real served-shell Chromium (CDP) checks when preinstalled Chromium is
  available: workflow view at desktop 1280x900, 200%-zoom-equivalent 640x450@DPR2
  and 320px reflow; DAG label bounding boxes; skip-link focus to the accessible
  table plus next Tab; node-focused viewport +/-/0/R/F shortcuts; pager focus /
  aria-rowindex observations; drawer dialog focus/inert/Escape/focus return;
  shell live-region announcements; freshness/limitation labels; malicious
  payload inertness in a real browser DOM; target sizes, contrast, focus-visible
  and no page-level horizontal scrolling.  When Chromium is absent these checks
  are skipped and recorded as a tooling limitation in accessibility.md instead of
  claiming a pass.
* The dedicated accessibility harness page (``dashboard/tests/frontend/
  a11y_harness.html``) served through the restricted allowlist harness and
  exercised in real Chromium, including its PASS/FAIL counters and reflow.

No third-party packages, installs or network access are used.  The restricted
shell rejects the canonical ``PYTHONDONTWRITEBYTECODE=1 python3 -B`` prefix, so
the plain allowlisted unittest command is used and dashboard bytecode created by
this process is removed at exit via the existing process-scoped cleanup imported
from ``phase2_accessibility_checks``.
"""
from __future__ import annotations

import html.parser
import http.client
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any

# Restricted test shells may reject `PYTHONDONTWRITEBYTECODE=1 python3 -B`;
# stop this process writing bytecode for the dashboard imports below.
sys.dont_write_bytecode = True

from dashboard.tests import phase2_accessibility_checks as p2  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
STATIC_ROOT = REPO_ROOT / "dashboard" / "static"
CSS_DIR = STATIC_ROOT / "css"
JS_DIR = STATIC_ROOT / "js"
VIEWS_DIR = JS_DIR / "views"
FRONTEND_DIR = REPO_ROOT / "dashboard" / "tests" / "frontend"
CASES_DIR = FRONTEND_DIR / "cases"
NODE_TESTS_DIR = FRONTEND_DIR / "node"
HARNESS_PATH = FRONTEND_DIR / "a11y_harness.html"
EVIDENCE_PATH = REPO_ROOT / "dashboard" / "evidence" / "accessibility.md"
PHASE2_EVIDENCE_PATH = REPO_ROOT / "dashboard" / "evidence" / "phase2-accessibility.md"

PHASE3_JS_FILES = (
    "dag-model.mjs",
    "dag-layout.mjs",
    "dag-render.mjs",
    "filters.mjs",
    "filter-state.mjs",
    "collapse.mjs",
    "task-drawer.mjs",
    "viewport.mjs",
)
PHASE3_VIEW_FILES = (
    "workflow.mjs",
    "workflow-filters.mjs",
)
PHASE3_CSS_FILES = (
    "workflow.css",
    "workflow-controls.css",
    "filters.css",
)
PHASE3_NODE_WRAPPERS = (
    "client-core.test.mjs",
    "dag.test.mjs",
    "drawer-viewport.test.mjs",
    "filter-ui.test.mjs",
    "markdown.test.mjs",
    "shell.test.mjs",
    "sse-client.test.mjs",
    "views-a.test.mjs",
    "views-b.test.mjs",
    "views-c.test.mjs",
    "views-d.test.mjs",
    "workflow-view.test.mjs",
)
PHASE3_FRESHNESS_STATES = (
    "ACTIVE",
    "WAITING",
    "IDLE",
    "COMPLETED",
    "FAILED",
    "BLOCKED",
    "REVIEWING",
    "STALE",
    "UNKNOWN",
)
HARNESS_REQUIRED_CSS = (
    "base.css",
    "layout.css",
    "components.css",
    "views-a.css",
    "views-b.css",
    "views-c.css",
    "filters.css",
    "workflow.css",
    "workflow-controls.css",
)
DANGEROUS_SCHEMES_RE = re.compile(r"^(?:javascript|data|vbscript|file)\s*:", re.I)


# --------------------------------------------------------------------------- helpers


def _read(rel: str | Path) -> str:
    path = Path(rel)
    if not path.is_absolute():
        path = REPO_ROOT / path
    return path.read_text(encoding="utf-8")


def _phase3_js_sources() -> dict[str, str]:
    sources: dict[str, str] = {}
    for name in PHASE3_JS_FILES:
        sources[f"dashboard/static/js/{name}"] = _read(JS_DIR / name)
    for name in PHASE3_VIEW_FILES:
        sources[f"dashboard/static/js/views/{name}"] = _read(VIEWS_DIR / name)
    return sources


def _phase3_css_sources() -> dict[str, str]:
    return {name: _read(CSS_DIR / name) for name in PHASE3_CSS_FILES}


def _strip_css_comments(css: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def _css_rule_bodies(css: str) -> list[tuple[str, str]]:
    return p2._css_rules(css)


def _has_css_rule(css: str, selector_substring: str, body_pattern: str | None = None) -> bool:
    for selector, body in _css_rule_bodies(css):
        if selector_substring in selector and (
            body_pattern is None or re.search(body_pattern, body)
        ):
            return True
    return False


def _run_child(command: list[str], *, timeout: float = 180.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        shell=False,
        env=p2._child_process_env(),
    )


def _parse_node_counts(output: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for label in ("tests", "pass", "fail", "cancelled", "skipped", "todo"):
        match = re.search(rf"(?:^|\n)\s*(?:ℹ|#)\s+{label}\s+(\d+)", output)
        if match:
            counts[label] = int(match.group(1))
    if not counts.get("tests"):
        match = re.search(r"tests\s+(\d+)\s+pass\s+(\d+)\s+fail\s+(\d+)", output)
        if match:
            counts = {
                "tests": int(match.group(1)),
                "pass": int(match.group(2)),
                "fail": int(match.group(3)),
            }
    return counts


# --------------------------------------------------------------------------- harness HTML parser


class _HtmlNode:
    __slots__ = ("tag", "attrs", "children", "text", "parent", "index")

    def __init__(self, tag: str, attrs: dict[str, str], parent: "_HtmlNode | None", index: int):
        self.tag = tag.lower()
        self.attrs = attrs
        self.children: list[_HtmlNode] = []
        self.text = ""
        self.parent = parent
        self.index = index

    def all_text(self) -> str:
        parts = [self.text]
        for child in self.children:
            parts.append(child.all_text())
        return "".join(parts)

    def descendants(self) -> list["_HtmlNode"]:
        out: list[_HtmlNode] = []
        for child in self.children:
            out.append(child)
            out.extend(child.descendants())
        return out

    def has_attr(self, name: str) -> bool:
        return name in self.attrs

    def hidden_ancestor(self) -> bool:
        node: _HtmlNode | None = self
        while node is not None:
            if "hidden" in node.attrs:
                return True
            node = node.parent
        return False


class _HarnessHTML(html.parser.HTMLParser):
    VOID_TAGS = frozenset(
        {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
    )

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _HtmlNode("#document", {}, None, -1)
        self.current = self.root
        self.nodes: list[_HtmlNode] = []
        self._counter = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {name.lower(): (value if value is not None else "") for name, value in attrs}
        self._counter += 1
        node = _HtmlNode(tag, attr_map, self.current, self._counter)
        self.current.children.append(node)
        self.nodes.append(node)
        if tag.lower() not in self.VOID_TAGS:
            self.current = node

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {name.lower(): (value if value is not None else "") for name, value in attrs}
        self._counter += 1
        node = _HtmlNode(tag, attr_map, self.current, self._counter)
        self.current.children.append(node)
        self.nodes.append(node)

    def handle_endtag(self, tag: str) -> None:
        target = tag.lower()
        node: _HtmlNode | None = self.current
        while node is not None and node.tag != target:
            node = node.parent
        if node is not None and node.parent is not None:
            self.current = node.parent

    def handle_data(self, data: str) -> None:
        self.current.text += data


def _parse_harness() -> tuple[_HarnessHTML, str]:
    raw = _read(HARNESS_PATH)
    parser = _HarnessHTML()
    parser.feed(raw)
    parser.close()
    return parser, raw


# --------------------------------------------------------------------------- static tests


class Phase2AccessibilityConfirmationTests(unittest.TestCase):
    """Confirm the Phase 2 accessibility checks/evidence remain green."""

    def test_phase2_static_checks_still_pass(self) -> None:
        collector = p2.CheckCollector()
        functions = [
            p2._check_files,
            p2._check_shell_html,
            p2._check_shell_legend,
            p2._check_no_inline_or_external,
            p2._check_css,
            p2._check_contrast,
            p2._check_shell_script_contracts,
            p2._check_views_static,
            p2._check_mutation_boundary,
            p2._check_freshness_and_limitations,
            p2._check_documents_and_focus,
            p2._check_cases_regression,
            p2._check_preflight,
        ]
        for function in functions:
            try:
                function(collector)
            except Exception as exc:  # noqa: BLE001 - surfaced as test failure
                self.fail(f"Phase 2 static check {function.__name__} raised {type(exc).__name__}: {exc}")
        failures = collector.failures + collector.gaps
        self.assertFalse(
            failures,
            "\n".join(f"{item['status']} {item['name']}: {item['detail']}" for item in failures),
        )
        self.assertTrue(collector.ok)
        self.assertGreater(collector.passed, 50, "Phase 2 static checks should execute a broad check set")

    def test_phase2_evidence_and_check_modules_present(self) -> None:
        for path in (
            REPO_ROOT / "dashboard" / "tests" / "phase2_accessibility_checks.py",
            REPO_ROOT / "dashboard" / "tests" / "test_phase2_accessibility.py",
            PHASE2_EVIDENCE_PATH,
        ):
            self.assertTrue(path.is_file(), f"missing Phase 2 accessibility artifact: {path}")
        evidence = _read(PHASE2_EVIDENCE_PATH)
        self.assertIn("PASS (475 passed, 0 failed, 0 gaps, 0 skipped", evidence)
        self.assertIn("browser.served_shell_summary", evidence)
        self.assertIn("desktop1280", evidence)
        self.assertIn("zoom200_640", evidence)
        self.assertIn("reflow320", evidence)
        self.assertIn("Q-002", evidence)
        for phrase in (
            "axe",
            "pa11y",
            "Playwright",
            "Firefox",
            "human screen-reader",
        ):
            self.assertIn(phrase, evidence, f"Phase 2 evidence must record Q-002 limitation {phrase!r}")
        self.assertNotRegex(evidence, r"\b(?:TODO|TBD|FIXME)\b")

    def test_phase2_evidence_records_zero_gaps_and_target_size_fix(self) -> None:
        evidence = _read(PHASE2_EVIDENCE_PATH)
        self.assertIn("ZERO DOCUMENTED TARGET-SIZE GAPS", evidence)
        self.assertIn("views-c.css", evidence)
        self.assertIn(".view-link", evidence)
        self.assertIn("0 gaps", evidence)


class Phase3StaticAccessibilityTests(unittest.TestCase):
    """Static Phase 3 accessibility and FR-011 escaping checks."""

    maxDiff = None

    def test_00_phase3_assets_present(self) -> None:
        required = [
            *(JS_DIR / name for name in PHASE3_JS_FILES),
            *(VIEWS_DIR / name for name in PHASE3_VIEW_FILES),
            *(CSS_DIR / name for name in PHASE3_CSS_FILES),
            *(NODE_TESTS_DIR / name for name in PHASE3_NODE_WRAPPERS),
            CASES_DIR / "workflow-view.cases.mjs",
            CASES_DIR / "drawer-viewport.cases.mjs",
            CASES_DIR / "filter-ui.cases.mjs",
            CASES_DIR / "dag.cases.mjs",
            HARNESS_PATH,
            EVIDENCE_PATH,
        ]
        missing = [str(path.relative_to(REPO_ROOT)) for path in required if not path.is_file()]
        self.assertFalse(missing, f"missing Phase 3 accessibility assets: {missing}")

    def test_01_no_inline_external_resources_or_mutation_controls(self) -> None:
        problems: list[str] = []
        for rel, source in _phase3_js_sources().items():
            if re.search(r"https?://", source, re.I):
                problems.append(f"{rel}:external-url")
            if re.search(r"fetch\(\s*[\"']https?://|import\s*\(?\s*[\"']https?://", source, re.I):
                problems.append(f"{rel}:external-fetch")
            for token in (
                "localStorage",
                "sessionStorage",
                "document.cookie",
                'method: "POST"',
                'method: "PUT"',
                'method: "PATCH"',
                'method: "DELETE"',
                "orchestration/orchctl.py --project",  # no engine invocation from frontend
            ):
                if token in source:
                    problems.append(f"{rel}:forbidden:{token}")
            if re.search(r"/api/[^\"'\s]*(?:approve|grant|migrate|replan|abort|unblock|assign)", source, re.I):
                problems.append(f"{rel}:control-api-path")
        for name, css in _phase3_css_sources().items():
            comments_stripped = _strip_css_comments(css)
            if re.search(r"@import\b|@font-face\b|url\s*\(|https?://", comments_stripped, re.I):
                problems.append(f"{name}:external-css-resource")
        self.assertFalse(problems, "; ".join(problems))

        # Phase 3 renderers create no form controls other than the labelled
        # read-only filter input/select in workflow-filters.mjs.
        all_js = "\n".join(_phase3_js_sources().values())
        self.assertNotRegex(all_js, r"createElement\(\s*[\"']form[\"']")
        self.assertNotRegex(all_js, r"createElement\(\s*[\"']textarea[\"']")
        self.assertNotRegex(all_js, r"type\s*:\s*[\"']submit[\"']")
        filter_js = _phase3_js_sources()["dashboard/static/js/views/workflow-filters.mjs"]
        self.assertRegex(filter_js, r'createElement\(\s*"input"')
        self.assertRegex(filter_js, r'createElement\(\s*"select"')
        self.assertIn('type: "search"', filter_js)
        # Only the two explicit read-only filter element creations are allowed.
        for rel, source in _phase3_js_sources().items():
            for tag in ("input", "select"):
                for match in re.finditer(rf"createElement\(\s*[\"']{tag}[\"']", source):
                    if rel != "dashboard/static/js/views/workflow-filters.mjs":
                        problems.append(f"{rel}:unexpected-form-control-{tag}")
        self.assertFalse(problems, "; ".join(problems))

        # Production shell HTML remains inline/external-clean after Phase 3 additions.
        index_html = _read("dashboard/static/index.html")
        self.assertNotRegex(index_html, r"<style\b|\sstyle\s*=|\son[a-z]+\s*=")
        self.assertNotRegex(index_html, r"https?://|(?:src|href)\s*=\s*[\"']//")

    def test_02_workflow_landmarks_headings_skip_link_and_table_alternative(self) -> None:
        workflow = _read(VIEWS_DIR / "workflow.mjs")
        filters = _read(VIEWS_DIR / "workflow-filters.mjs")
        workflow_css = _read(CSS_DIR / "workflow.css")
        self.assertIn('"data-role": "workflow-view"', workflow)
        self.assertIn('"aria-labelledby": `${viewPrefix}-heading`', workflow)
        self.assertRegex(workflow, r'createElement\(\s*"h2"')
        self.assertIn('"data-role": "workflow-graph-section"', workflow)
        self.assertIn('"data-role": "workflow-table-section"', workflow)
        self.assertIn('"data-role": "workflow-reviews-section"', workflow)
        self.assertIn('"data-role": "workflow-legend"', workflow)
        self.assertIn('"aria-label": "Scrollable workflow dependency graph"', workflow)
        self.assertIn('"aria-label": "Scrollable accessible task table"', workflow)
        self.assertIn('"aria-label": "Scrollable wave gate and dependency table"', workflow)
        self.assertIn('"aria-label": "Workflow filters"', filters)
        self.assertIn('role: "search"', filters)
        # Skip graph link and focusable table target (not display:none).
        self.assertIn('href: `#${WORKFLOW_TABLE_ID}`', workflow)
        self.assertIn('text: "Skip graph to accessible task table"', workflow)
        self.assertIn('"tabindex": "-1"', workflow)
        self.assertIn('"data-focus-key": "workflow:table-target"', workflow)
        self.assertIn('"data-skip-target": "true"', workflow)
        self.assertIn("focusTableTarget()", workflow)
        self.assertIn('domCore.focusElement(table)', workflow)
        # Table alternative is a real visible semantic table/grid.
        self.assertRegex(workflow, r'createElement\(\s*"table"')
        self.assertIn('role: "grid"', workflow)
        self.assertRegex(workflow, r'createElement\(\s*"caption"')
        self.assertIn('scope: "col"', workflow)
        self.assertIn('scope: "row"', workflow)
        self.assertIn('role: "gridcell"', workflow)
        self.assertIn('role: "rowheader"', workflow)
        self.assertIn('aria-rowcount', workflow)
        self.assertIn("Previous page", workflow)
        self.assertIn("Next page", workflow)
        self.assertIn('"aria-live": "polite"', workflow)
        # CSS keeps the table alternative visible and scrollable internally.
        self.assertFalse(_has_css_rule(workflow_css, ".wf-table", r"display\s*:\s*none"))
        self.assertFalse(_has_css_rule(workflow_css, ".wf-table-host", r"display\s*:\s*none"))
        self.assertTrue(_has_css_rule(workflow_css, ".wf-table-wrap", r"overflow-x\s*:\s*auto"))
        self.assertTrue(_has_css_rule(workflow_css, ".wf-table-host", r"display\s*:\s*flex"))
        self.assertIn("display: table-cell", workflow_css)

    def test_03_labeled_controls_filters_drawer_and_buttons(self) -> None:
        workflow = _read(VIEWS_DIR / "workflow.mjs")
        filters = _read(VIEWS_DIR / "workflow-filters.mjs")
        drawer = _read(JS_DIR / "task-drawer.mjs")
        viewport = _read(JS_DIR / "viewport.mjs")
        # Workflow filters: every control has an associated label and accessible name.
        self.assertRegex(filters, r'createElement\(\s*"label"')
        self.assertIn("attrs: { for: id }", filters)
        self.assertIn('"aria-label": definition.label', filters)
        self.assertIn('"aria-describedby": helpId', filters)
        self.assertIn('"aria-controls": resultsId', filters)
        self.assertIn('"aria-labelledby": headingId', filters)
        self.assertIn("FILTER_CONTROL_DEFINITIONS", filters)
        for key in ("query", "status", "freshness", "wave", "agent", "agentProfile", "reviewGate"):
            self.assertIn(f'key: "{key}"', _read(JS_DIR / "filter-state.mjs"))
        # Button controls are type=button with names/states.
        self.assertIn('type: "button"', workflow)
        self.assertIn('"aria-label": label', workflow)
        self.assertIn('"aria-keyshortcuts"', workflow)
        self.assertIn('"aria-expanded": control.ariaExpanded', workflow)
        self.assertIn('"data-drawer-initial-focus": "true"', drawer)
        self.assertIn('"aria-label": TASK_DRAWER_CLOSE_LABEL', drawer)
        self.assertIn('"aria-label": TASK_DRAWER_RETRY_LABEL', drawer)
        self.assertIn('type: "button"', drawer)
        self.assertIn('setAttribute("type", "button")', viewport)
        self.assertIn('setAttribute("aria-label", control.ariaLabel)', viewport)
        self.assertIn('setAttribute("aria-keyshortcuts", control.keyShortcuts)', viewport)
        self.assertIn('role", "toolbar"', viewport)
        self.assertIn('aria-label", "Graph viewport controls"', viewport)
        # Read-only controls only: no submit/mutation action labels in Phase 3.
        all_js = "\n".join(_phase3_js_sources().values())
        self.assertNotRegex(
            all_js,
            r"(?:label|text)\s*:\s*[\"'](?:Approve|Deny|Start|Stop|Delete|Submit|Abort|Replan|Block|Unblock|Grant|Migrate)\b",
        )
        self.assertIn("Read-only workflow view", workflow)
        self.assertIn("cannot schedule or parallelize work", workflow)

    def test_04_aria_live_polite_coalescing_and_initial_suppression(self) -> None:
        state_js = _read(JS_DIR / "state.mjs")
        app_js = _read(JS_DIR / "app.mjs")
        filters = _read(VIEWS_DIR / "workflow-filters.mjs")
        workflow = _read(VIEWS_DIR / "workflow.mjs")
        drawer = _read(JS_DIR / "task-drawer.mjs")
        viewport = _read(JS_DIR / "viewport.mjs")
        # Shell queue: polite channel, initial suppression, coalescing/throttle, dedupe.
        self.assertIn('ANNOUNCEMENT_CHANNEL = "polite"', state_js)
        self.assertIn("suppressInitial = options.suppressInitial !== false", state_js)
        self.assertIn('if (initialLoad && kind !== "error")', state_js)
        self.assertIn("function completeInitialLoad", state_js)
        self.assertIn("announceRefresh", state_js)
        self.assertIn("existingIndex >= 0", state_js)
        self.assertIn("coalesced += 1", state_js)
        self.assertIn("minIntervalMs", state_js)
        self.assertIn("maxQueue", state_js)
        self.assertIn("lastAnnouncedConnection", state_js)
        self.assertIn("createShellAnnouncer", app_js)
        self.assertIn("completeInitialLoadOnce", app_js)
        self.assertIn('shellAnnouncer.setLiveRegion(byId("shell-live-region"))', app_js)
        # Filter live region: polite, visually hidden, initial empty, coalesced/deduped announcements.
        self.assertIn('"data-role": "filter-live-region"', filters)
        self.assertIn('role: "status"', filters)
        self.assertIn('"aria-live": "polite"', filters)
        self.assertIn('"aria-atomic": "true"', filters)
        self.assertIn("visually-hidden wf-filter-live", filters)
        self.assertNotIn('text: "Filter', filters)  # live region starts empty
        self.assertIn("FILTER_ANNOUNCEMENT_COALESCE_KEY", filters)
        self.assertIn("announceFilterState", filters)
        self.assertIn("lastAnnouncedText", filters)
        self.assertIn("emitAnnouncement", filters)
        self.assertIn("target: \"shell\"", filters)
        # Workflow status regions are polite; error is assertive role alert only.
        self.assertIn('"data-role": "workflow-selection-status"', workflow)
        self.assertIn('role: "status"', workflow)
        self.assertIn('"aria-live": "polite"', workflow)
        self.assertIn('"aria-live": "assertive"', workflow)  # error panel
        self.assertIn('role: "status"', drawer)
        self.assertIn('"aria-live": "polite"', drawer)
        self.assertIn('aria-live", "polite"', viewport)
        # No duplicate shell connection live region is rendered by the workflow view.
        self.assertNotIn("connection-banner", workflow)
        self.assertNotIn('id="shell-live-region"', workflow)

    def test_05_dialog_drawer_aria_modal_roles_inert_and_focus_return(self) -> None:
        drawer = _read(JS_DIR / "task-drawer.mjs")
        workflow = _read(VIEWS_DIR / "workflow.mjs")
        dag_render = _read(JS_DIR / "dag-render.mjs")
        for token in (
            'TASK_DRAWER_ROLE = "dialog"',
            '"aria-modal": "true"',
            '"aria-labelledby": titleId',
            '"aria-describedby": descriptionId',
            'tabindex: "-1"',
            "applyDrawerBackgroundInert",
            "restoreDrawerBackgroundInert",
            "setInert",
            '"aria-hidden"',
            "trapFocusKeydown",
            "handleDrawerKeydown",
            "isFocusContainedInDrawer",
            "focusDrawerOrigin",
            "restoredFocus",
            "moveFocusIntoDrawer",
            'if (key === "Escape" || key === "Esc")',
        ):
            self.assertIn(token, drawer, f"task-drawer.mjs missing dialog/focus contract token: {token}")
        for token in (
            "handleDrawerClose",
            "drawerOriginFocusKey",
            "state.drawerOriginElement",
            "domCore.focusElement(current)",
            "setHidden(bodyHost",
            "mountTaskDrawer",
            "taskDrawer.mountTaskDrawer",
            "state.drawerHandle.open",
        ):
            self.assertIn(token, workflow, f"workflow.mjs missing drawer integration token: {token}")
        for token in (
            "renderTaskDrawerBody",
            "renderTaskDrawerError",
            "renderTaskDrawerLoading",
            "drawer-loading",
            "drawer-error",
            "drawer-retry",
        ):
            self.assertIn(token, drawer, f"task-drawer.mjs missing drawer state token: {token}")
        # No positive tabindex anywhere in Phase 3 files/views and no custom trap marker.
        all_text = "\n".join(
            [*_phase3_js_sources().values(), _read("dashboard/static/index.html"), HARNESS_PATH.read_text(encoding="utf-8")]
        )
        tabindex_values = re.findall(r'tabindex["\']?\s*[:=]\s*["\']?([+-]?\d+)', all_text)
        self.assertTrue(all(int(value) <= 0 for value in tabindex_values), f"positive tabindex: {sorted(set(tabindex_values))}")
        self.assertNotIn('tabindex="1"', all_text)
        # Graph nodes/table use roving focus and Escape returns to origin.
        self.assertIn("setRovingFocus", dag_render)
        self.assertIn("focusNode", dag_render)
        self.assertIn("activeRowId", workflow)
        self.assertIn("focusDrawerOrigin(origin, doc)", drawer)

    def test_06_css_focus_visible_reduced_motion_targets_and_reflow(self) -> None:
        css_sources = _phase3_css_sources()
        all_css = {name: _strip_css_comments(text) for name, text in css_sources.items()}
        base = _read(CSS_DIR / "base.css")
        self.assertIn("--target-min: 24px", base)

        # Focus-visible 3px solid focus token in every Phase 3 stylesheet.
        focus_pattern = r"outline\s*:\s*3px\s+solid\s+var\(--color-focus(?:,\s*#[0-9a-fA-F]{3,6})?\)"
        for name, css in all_css.items():
            self.assertTrue(
                _has_css_rule(css, ":focus-visible", focus_pattern),
                f"{name}: missing 3px focus-visible outline",
            )
            self.assertIn("outline-offset", css, f"{name}: focus outline offset missing")

        # Reduced motion: every transition/animation is guarded and reductions kill motion.
        for name, css in all_css.items():
            self.assertIn("prefers-reduced-motion: reduce", css, f"{name}: missing reduced-motion reduce rule")
            self.assertIn(
                "prefers-reduced-motion: no-preference", css, f"{name}: missing no-preference guard"
            )
            if re.search(r"(?:transition|animation)\s*:", css):
                self.assertIn(
                    "animation: none !important",
                    css,
                    f"{name}: transitions/animations must be disabled under reduced motion",
                )
                self.assertIn("transition: none !important", css, f"{name}: transitions must be disabled")
                self.assertIn("scroll-behavior: auto !important", css, f"{name}: smooth scroll must be reduced")

        # Target sizes >= 24 CSS px for every interactive control selector.
        target_rules = [
            ("workflow.css", ".wf-control"),
            ("workflow.css", ".wf-retry"),
            ("workflow.css", ".wf-table-link"),
            ("workflow.css", ".wf-link"),
            ("workflow.css", ".wf-badge"),
            ("workflow.css", ".wf-collapse-control"),
            ("workflow.css", ".wf-cell-stack"),
            ("workflow.css", ".wf-drawer-close"),
            ("workflow.css", ".wf-drawer-retry"),
            ("workflow.css", ".wf-drawer-dependency-link"),
            ("workflow-controls.css", ".wf-drawer-close"),
            ("workflow-controls.css", ".wf-drawer-retry"),
            ("workflow-controls.css", ".wf-drawer-dependency-link"),
            ("workflow-controls.css", ".wf-viewport-control"),
            ("workflow-controls.css", ".wf-collapse-control"),
            ("workflow-controls.css", ".wf-viewport-status"),
            ("filters.css", ".wf-filter-input"),
            ("filters.css", ".wf-filter-select"),
            ("filters.css", ".wf-filter-clear-all"),
            ("filters.css", ".wf-filter-chip-remove"),
            ("filters.css", ".wf-filter-chip"),
        ]
        missing_target = []
        for name, selector in target_rules:
            css = all_css[name]
            if selector == ".wf-cell-stack":
                if not _has_css_rule(css, selector, r"display\s*:\s*flex"):
                    missing_target.append(f"{name}:{selector}:display-flex")
                continue
            hit = False
            for rule_selector, body in _css_rule_bodies(css):
                if selector in rule_selector and re.search(
                    r"min-(?:height|width)\s*:\s*(?:var\(--target-min(?:,\s*24px)?\)|[2-9]\d(?:\d+)?px)",
                    body,
                ):
                    hit = True
                    break
            if not hit:
                missing_target.append(f"{name}:{selector}")
        self.assertFalse(missing_target, f"missing >=24px target CSS: {missing_target}")

        # No flex table cells; keep td/th as table cells with inner wrapper.
        for name, css in all_css.items():
            for selector, body in _css_rule_bodies(css):
                if re.search(r"(?:^|[\s,>])(?:td|th)\b|\.wf-cell(?:-|\b)", selector) and "wf-cell-stack" not in selector:
                    self.assertNotRegex(
                        body,
                        r"display\s*:\s*flex",
                        f"{name}: table cell selector {selector!r} overrides display:table-cell with flex",
                    )
            self.assertNotRegex(css, r"\.wf-cell-stack\s*\{[^}]*display\s*:\s*none")

        # Reflow/320px/200% rules and wrapping.
        self.assertIn("overflow-wrap: anywhere", all_css["workflow.css"])
        self.assertIn("min-width: 0", all_css["workflow.css"])
        self.assertIn("max-width: 100%", all_css["workflow.css"])
        self.assertIn("@media (max-width: 320px)", all_css["workflow.css"])
        self.assertIn("@media (max-width: 768px)", all_css["workflow.css"])
        self.assertIn("@media (max-width: 480px)", all_css["workflow.css"])
        self.assertIn("@media (max-width: 320px)", all_css["workflow-controls.css"])
        self.assertIn("@media (max-width: 768px)", all_css["workflow-controls.css"])
        self.assertIn("@media (max-width: 320px)", all_css["filters.css"])
        self.assertIn("@media (max-width: 480px)", all_css["filters.css"])
        self.assertIn("max-height: 11rem", all_css["workflow.css"])
        self.assertIn("overflow-y: auto", all_css["workflow.css"])
        self.assertIn("overflow-x: auto", all_css["workflow.css"])
        self.assertIn("overflow-wrap: anywhere", all_css["filters.css"])
        self.assertIn("min-width: 0", all_css["filters.css"])
        self.assertIn("overflow-wrap: anywhere", all_css["workflow-controls.css"])
        self.assertIn("min-width: 0", all_css["workflow-controls.css"])
        # No hiding content at narrow widths; collapse toolbar stays scrollable/compact.
        for name, css in all_css.items():
            self.assertNotRegex(
                css,
                r"@media\s*\(max-width:\s*320px\)\s*\{[^}]*display\s*:\s*none",
                f"{name}: 320px media query hides content",
            )
        # 20-wave collapse toolbar remains compact/scrollable at narrow width.
        self.assertTrue(_has_css_rule(all_css["workflow.css"], ".wf-collapse-controls", r"max-height\s*:\s*10rem"))
        self.assertTrue(_has_css_rule(all_css["workflow.css"], ".wf-collapse-controls", r"overflow-y\s*:\s*auto"))

    def test_07_non_color_cues_freshness_limitations_and_legends(self) -> None:
        format_js = _read(JS_DIR / "format.mjs")
        workflow = _read(VIEWS_DIR / "workflow.mjs")
        dag_render = _read(JS_DIR / "dag-render.mjs")
        dag_model = _read(JS_DIR / "dag-model.mjs")
        drawer = _read(JS_DIR / "task-drawer.mjs")
        # Nine freshness states with icon + label + tone/description metadata.
        for state in PHASE3_FRESHNESS_STATES:
            self.assertIn(f"{state}: Object.freeze", format_js)
        self.assertIn('icon: "●"', format_js)
        self.assertIn("ACTIVE_NOT_LIVENESS_LIMITATION", format_js)
        self.assertIn("IN_PROGRESS alone never implies ACTIVE", format_js)
        self.assertIn("VERIFIED_LIMITATION", format_js)
        self.assertIn("not provider-side attestation", format_js)
        self.assertIn("DERIVED_AUTHORITY_LIMITATION", format_js)
        self.assertIn("orchestration/orchctl.py", format_js)
        # Workflow view renders non-color text/icon/aria badges and legends.
        for token in (
            "SERIALIZATION_LEGEND",
            "not proof of parallel execution",
            "Freshness states (evidence-age based, not live liveness)",
            "Task, wave and review-gate states",
            "Model verification and data limitations",
            "ACTIVE_NOT_LIVENESS_LIMITATION",
            "VERIFIED_LIMITATION",
            "DERIVED_AUTHORITY_LIMITATION",
            "role: \"img\"",
            "\"aria-label\": ariaLabel",
            "iconSpan",
            "labelSpan",
            "data-tone",
        ):
            self.assertIn(token, workflow, f"workflow.mjs missing non-color/legend token: {token}")
        for token in (
            "SERIALIZATION_LEGEND",
            "not proof of parallel execution",
            "Ownership mode serializes shared-tree writers",
            "cannot schedule or parallelize work",
            "ACTIVE_NOT_LIVENESS_LIMITATION",
            "Last evidence:",
            "No evidence timestamp",
            "Freshness ${state}",
            "VERIFIED_LIMITATION",
        ):
            self.assertIn(token, format_js + dag_model + dag_render + workflow + drawer)
        # Table freshness cell: state badge + reason + last evidence + limitation.
        self.assertIn('"data-freshness-state": state', workflow)
        self.assertIn('"data-freshness-reason": attrText(reasonCode', workflow)
        self.assertIn('"data-last-evidence": attrText(node.lastEvidenceAt', workflow)
        self.assertIn('text: `Reason: ${reasonText}', workflow)
        self.assertIn("text: evidenceLabel", workflow)
        self.assertIn("formatCore.ACTIVE_NOT_LIVENESS_LIMITATION", workflow)
        self.assertIn("formatCore.VERIFIED_LIMITATION", workflow)
        self.assertIn("formatCore.DERIVED_AUTHORITY_LIMITATION", workflow)
        # Graph nodes carry textual freshness state/reason/last evidence/limitations.
        self.assertIn("`Freshness ${freshness.state}", dag_render)
        self.assertIn("Reason: ${freshness.reasonText}", dag_render)
        self.assertIn("${freshness.evidenceLabel}", dag_render)
        self.assertIn("${freshness.limitation}", dag_render)
        self.assertIn('"data-freshness-state": attributeText(freshness.state', dag_render)
        self.assertIn('"data-last-evidence": attributeText(', dag_render)
        self.assertIn("title: attributeText(tooltip", dag_render)
        # Drawer freshness block carries state/reason/evidence/limitation + badge.
        for token in (
            "renderTaskFreshnessBlock",
            '"data-freshness-state": formatted.state',
            "`Reason: ${formatted.reasonText}",
            "formatted.evidenceLabel",
            "ACTIVE_NOT_LIVENESS_LIMITATION",
            "VERIFIED_LIMITATION",
            "TASK_DRAWER_READONLY_NOTE",
        ):
            self.assertIn(token, drawer)
        # Legends specifically state no false parallelism and dependency-vs-serialization.
        self.assertIn("not proof of parallel execution", dag_model)
        self.assertIn("not proof of parallel execution", workflow)
        self.assertIn("Ownership mode serializes shared-tree writers", workflow)
        self.assertIn("Dependency and serialization legend", workflow)
        # Review/finding surfaces retain derived limitation text and skill icons/text.
        self.assertIn("Derived review-gate summary", workflow)
        self.assertIn("authoritative gate enforcement remains in orchestration/orchctl.py", workflow)

    def test_08_no_unsafe_html_sinks_in_phase3_renderers(self) -> None:
        problems: list[str] = []
        for rel, source in _phase3_js_sources().items():
            for sink in (
                "innerHTML",
                "outerHTML",
                "insertAdjacentHTML",
                "insertAdjacentText",
                "document.write",
                "document.writeln",
                "new Function",
                "srcdoc",
            ):
                if sink in source:
                    problems.append(f"{rel}:sink:{sink}")
            if re.search(r"(?<![A-Za-z0-9_])eval\s*\(", source):
                problems.append(f"{rel}:sink:eval(")
            if 'setAttribute("style"' in source or "setAttribute('style'" in source:
                problems.append(f"{rel}:sink:setAttribute-style")
            if re.search(
                r"createElement(?:NS)?\(\s*[\"'](?:script|style|iframe|object|embed|link|meta|base|template)[\"']",
                source,
            ):
                problems.append(f"{rel}:unsafe-element-creation")
        self.assertFalse(problems, "; ".join(problems))

        workflow = _read(VIEWS_DIR / "workflow.mjs")
        drawer = _read(JS_DIR / "task-drawer.mjs")
        dag_render = _read(JS_DIR / "dag-render.mjs")
        dom_js = _read(JS_DIR / "dom.mjs")
        # Safe DOM/text-node primitives and attribute validation are used.
        for source, label in ((workflow, "workflow.mjs"), (drawer, "task-drawer.mjs"), (dag_render, "dag-render.mjs")):
            self.assertIn("domCore.createElement", source, f"{label} must use safe DOM creation")
            self.assertIn("domCore.appendChildren", source, f"{label} must use safe append")
            self.assertIn("text", source, f"{label} must render text nodes/props")
        self.assertIn("BLOCKED_ATTRIBUTES", dom_js)
        self.assertIn("BLOCKED_HTML_TAGS", dom_js)
        self.assertIn("isSafeUrlAttributeValue", dom_js)
        self.assertIn("lower.startsWith(\"on\")", dom_js)
        self.assertIn("textContent", dom_js)
        # Attribute-bound text neutralizes dangerous schemes and angle brackets.
        self.assertIn("DANGEROUS_SCHEME_RE", dag_render)
        self.assertIn("attributeText", dag_render)
        self.assertIn("safeDomId", dag_render)
        self.assertIn("cleanAttrText", drawer)
        self.assertIn("attrText", workflow)
        self.assertIn("domCore.isSafeUrlAttributeValue(\"href\", link.href)", workflow)
        # Review/finding rendering surfaces are text-only: no anchors or hrefs.
        review_start = workflow.index("function renderReviewsContent")
        review_end = workflow.index("// --------------------------------------------------------------------------- mount")
        review_segment = workflow[review_start:review_end]
        self.assertNotIn("href", review_segment)
        self.assertNotIn('createElement(\n            "a"', review_segment)
        self.assertNotIn('"a"', review_segment)
        # Drawer review/finding renderers and detail content are text-only.
        for fn_start, fn_end in (
            ("function renderReviewCard", "function renderTestItem"),
            ("export function renderTaskDetailContent", "export function renderTaskDrawerBody"),
        ):
            start = drawer.index(fn_start)
            end = drawer.index(fn_end)
            segment = drawer[start:end]
            self.assertNotIn("href", segment)
            self.assertNotIn('element(doc, "a"', segment)
            self.assertNotIn("raw: true", segment)
        # The only anchors created in the workflow view are validated recovery links.
        anchor_creations = re.findall(r"createElement\(\s*\"a\"", workflow)
        self.assertLessEqual(len(anchor_creations), 3)
        # DAG model HTML strings are escaped (only model-level escaped fields, never sinks).
        dag_model = _read(JS_DIR / "dag-model.mjs")
        self.assertIn("escapeHtml", dag_model)
        self.assertIn("escapeDisplay", dag_model)
        self.assertIn("&lt;", _read(JS_DIR / "format.mjs"))

    def test_09_explicit_fr011_payload_rendering_drawer_and_reviews(self) -> None:
        workflow = _read(VIEWS_DIR / "workflow.mjs")
        drawer = _read(JS_DIR / "task-drawer.mjs")
        cases_wf = _read(CASES_DIR / "workflow-view.cases.mjs")
        cases_dv = _read(CASES_DIR / "drawer-viewport.cases.mjs")
        # Static confirmation that the payload classes are present and rendered text-only.
        for payload in (
            "<script>alert(\"xss\")</script>",
            "onerror=\"alert(1)\"",
            "onclick=\"alert(4)\"",
            "<iframe src=\"javascript:alert(1)\"",
            "javascript:alert(1)",
            "data:text/html",
            "vbscript:msgbox(1)",
            "file:///etc/passwd",
            "<a href=\"javascript:alert(3)\"",
        ):
            self.assertIn(payload, cases_wf + cases_dv, f"missing malicious payload class: {payload}")
        self.assertIn("malicious state fields render as inert text", cases_wf)
        self.assertIn("safe text-only rendering", cases_dv)
        self.assertIn("malformed ids", cases_dv)
        # Renderer sources keep text-only path for review/finding/task-detail fields.
        self.assertIn("text: cleanText(finding.description", workflow)
        self.assertIn("text: cleanText(review.summary", workflow)
        self.assertIn("text: finding.description", drawer)
        self.assertIn("text: review.summary", drawer)
        self.assertIn("value: detail.objective", drawer)
        self.assertIn("value: detail.description", drawer)
        self.assertNotIn("innerHTML", workflow + drawer)

        node = shutil.which("node")
        if not node:
            self.skipTest("Node >=20 unavailable; FR-011 payload rendering cases require Node (browser harness fallback documented)")
        workflow_cases_url = (CASES_DIR / "workflow-view.cases.mjs").resolve().as_uri()
        drawer_cases_url = (CASES_DIR / "drawer-viewport.cases.mjs").resolve().as_uri()
        script = f"""
import {{ cases as wfCases }} from {json.dumps(workflow_cases_url)};
import {{ cases as dvCases }} from {json.dumps(drawer_cases_url)};
const selected = [];
function pick(list, label, needles) {{
  const found = list.filter((entry) =>
    needles.every((needle) => String(entry.name).toLowerCase().includes(needle))
  );
  if (found.length === 0) {{
    throw new Error("missing payload case: " + label);
  }}
  for (const entry of found) selected.push(entry);
}}
pick(wfCases, "workflow malicious state fields", ["malicious state fields"]);
pick(dvCases, "drawer safe text-only rendering", ["safe text-only rendering"]);
pick(dvCases, "drawer malformed ids", ["malformed ids"]);
for (const entry of selected) {{
  await entry.fn();
  console.log("PASS: " + entry.name);
}}
console.log("RUN=" + selected.length);
"""
        completed = _run_child([node, "--input-type=module", "--eval", script], timeout=120.0)
        output = (completed.stdout or "") + (completed.stderr or "")
        self.assertEqual(completed.returncode, 0, f"FR-011 payload cases failed:\n{output}")
        self.assertIn("malicious state fields render as inert text", output)
        self.assertIn("safe text-only rendering", output)
        self.assertIn("malformed ids", output)
        self.assertRegex(output, r"RUN=[3-9]")

    def test_10_phase3_node_wrappers_full_suite(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("Node >=20 unavailable in preflight; restricted browser harness fallback applies")
        wrappers = [str((NODE_TESTS_DIR / name).relative_to(REPO_ROOT)) for name in PHASE3_NODE_WRAPPERS]
        missing = [path for path in wrappers if not (REPO_ROOT / path).is_file()]
        self.assertFalse(missing, f"missing Node wrappers: {missing}")
        completed = _run_child([node, "--test", *wrappers], timeout=180.0)
        output = (completed.stdout or "") + (completed.stderr or "")
        counts = _parse_node_counts(output)
        self.assertEqual(completed.returncode, 0, f"Node wrapper suite failed (counts={counts}):\n{output[-4000:]}")
        self.assertEqual(counts.get("fail"), 0, f"Node wrapper failures reported: {counts}\n{output[-2000:]}")
        self.assertTrue(counts.get("tests", 0) >= 192, f"expected >=192 Node tests, got {counts}")
        self.assertEqual(counts.get("pass"), counts.get("tests"), f"not all Node tests passed: {counts}")
        self.assertEqual(counts.get("skipped", 0), 0, f"unexpected skipped Node tests: {counts}")

    def test_11_a11y_harness_static_structure_accessibility_and_payloads(self) -> None:
        parser, raw = _parse_harness()
        nodes = parser.nodes
        lower = raw.lower()
        # Document metadata and script/style/handler hygiene.
        self.assertIn("<!doctype html>", lower)
        self.assertIn('<html lang="en">', raw)
        self.assertIn('name="viewport"', raw)
        self.assertIn('content="width=device-width, initial-scale=1"', raw)
        self.assertNotRegex(raw, r"\son[a-z]+\s*=", "inline event handler attribute in harness")
        self.assertNotRegex(raw, r"<style\b|\sstyle\s*=", "inline style in harness")
        self.assertNotRegex(raw, r"https?://", "external URL in harness")
        script_nodes = [n for n in nodes if n.tag == "script"]
        self.assertEqual(len(script_nodes), 1, "harness must have exactly one external module script")
        script = script_nodes[0]
        self.assertEqual(script.attrs.get("type"), "module")
        self.assertEqual(script.attrs.get("src"), "/frontend/testkit.mjs")
        self.assertEqual(script.all_text().strip(), "", "harness script must be external (no inline script)")
        self.assertIn('data-testkit-boot="browser-harness"', raw)
        self.assertIn('data-a11y-harness="phase2-phase3"', raw)
        # Same-origin resources only and real CSS loaded.
        css_links = [n for n in nodes if n.tag == "link" and n.attrs.get("rel") == "stylesheet"]
        hrefs = [n.attrs.get("href", "") for n in css_links]
        for name in HARNESS_REQUIRED_CSS:
            self.assertIn(f"/static/css/{name}", hrefs, f"harness missing real CSS link {name}")
        self.assertTrue(all(href.startswith("/static/css/") for href in hrefs))
        for node in nodes:
            for attr in ("href", "src", "action", "formaction", "poster"):
                value = node.attrs.get(attr)
                if value is None:
                    continue
                if attr in ("href", "src") and node.tag in ("link", "script"):
                    self.assertTrue(value.startswith("/static/") or value.startswith("/frontend/"), f"non-allowlisted resource {value}")
                    continue
                self.assertFalse(
                    value.startswith("//") or re.match(r"^[a-z][a-z0-9+.-]*:", value, re.I) and not value.startswith("#"),
                    f"external or dangerous URL attribute {attr}={value!r}",
                )
        # Dangerous live elements absent from the static document.
        for tag in ("img", "iframe", "object", "embed", "video", "audio", "source", "form"):
            self.assertFalse(any(n.tag == tag for n in nodes), f"harness must not contain <{tag}>")
        for node in nodes:
            for attr_name, attr_value in node.attrs.items():
                self.assertFalse(attr_name.startswith("on"), f"event handler attribute {attr_name}")
                if attr_name in ("href", "src"):
                    self.assertFalse(DANGEROUS_SCHEMES_RE.match(attr_value.strip()), f"dangerous URL {attr_value!r}")
        # Landmarks, skip link, headings.
        tags = [n.tag for n in nodes]
        self.assertIn("header", tags)
        self.assertIn("nav", tags)
        self.assertIn("main", tags)
        self.assertIn("footer", tags)
        nav_labels = {n.attrs.get("aria-label") for n in nodes if n.tag == "nav"}
        self.assertIn("Project switcher", nav_labels)
        self.assertIn("Project views", nav_labels)
        main_nodes = [n for n in nodes if n.tag == "main"]
        self.assertEqual(len(main_nodes), 1)
        self.assertEqual(main_nodes[0].attrs.get("id"), "main-content")
        self.assertEqual(main_nodes[0].attrs.get("tabindex"), "-1")
        skip_links = [
            n for n in nodes if n.tag == "a" and "skip-link" in n.attrs.get("class", "").split()
        ]
        self.assertEqual(len(skip_links), 1, "one skip link")
        self.assertEqual(skip_links[0].attrs.get("href"), "#main-content")
        self.assertEqual(skip_links[0].index, min(n.index for n in nodes if n.tag == "a"), "skip link must be first link")
        self.assertLess(skip_links[0].index, min(n.index for n in nodes if n.tag == "main"), "skip link before main")
        heading_nodes = [n for n in nodes if re.fullmatch(r"h[1-6]", n.tag) and not n.hidden_ancestor()]
        levels = [int(n.tag[1]) for n in heading_nodes]
        self.assertTrue(levels and levels[0] == 1, "document starts with h1")
        self.assertEqual(levels.count(1), 1, "exactly one visible h1")
        for previous, current in zip(levels, levels[1:]):
            self.assertLessEqual(current, previous + 1, f"heading level skip h{previous}->h{current}")
        # Accessible names for all interactive controls and labelled by/described by targets.
        ids = {n.attrs.get("id") for n in nodes if n.attrs.get("id")}
        labels_for = {
            n.attrs.get("for"): n.all_text().strip()
            for n in nodes
            if n.tag == "label" and n.attrs.get("for")
        }
        def _accessible_name(node: _HtmlNode) -> str:
            aria = (node.attrs.get("aria-label") or "").strip()
            if aria:
                return aria
            labelledby = (node.attrs.get("aria-labelledby") or "").strip()
            if labelledby:
                parts = [n.all_text().strip() for n in nodes if n.attrs.get("id") in labelledby.split()]
                if any(parts):
                    return " ".join(part for part in parts if part)
            if node.tag in ("input", "select", "textarea"):
                return labels_for.get(node.attrs.get("id"), "")
            return node.all_text().strip()
        for node in nodes:
            if node.tag in ("input", "select", "textarea"):
                self.assertTrue(node.attrs.get("id"), f"control missing id: {node.attrs}")
                self.assertTrue(
                    _accessible_name(node) or labels_for.get(node.attrs.get("id")),
                    f"unlabelled control: {node.tag} {node.attrs}",
                )
            if node.tag in ("button", "a") or (node.tag == "rect" and "tabindex" in node.attrs):
                self.assertTrue(_accessible_name(node), f"unlabelled interactive element: {node.tag} {node.attrs}")
            for attr in ("aria-labelledby", "aria-describedby", "aria-controls"):
                refs = (node.attrs.get(attr) or "").split()
                for ref in refs:
                    self.assertIn(ref, ids, f"{attr} references missing id {ref!r}")
        # Results region and PASS/FAIL counters.
        for result_id in ("harness-status", "harness-summary", "harness-total", "harness-passed", "harness-failed", "harness-results"):
            self.assertIn(result_id, ids, f"harness missing results element #{result_id}")
        status = next(n for n in nodes if n.attrs.get("id") == "harness-status")
        self.assertEqual(status.attrs.get("role"), "status")
        self.assertEqual(status.attrs.get("aria-live"), "polite")
        self.assertEqual(status.attrs.get("aria-atomic"), "true")
        self.assertIn("PASS", raw)
        self.assertIn("FAIL", raw)
        # Live regions: shell live region, filter live region, selection/viewport statuses.
        live_nodes = [n for n in nodes if n.attrs.get("aria-live") == "polite"]
        self.assertGreaterEqual(len(live_nodes), 3)
        shell_live = next(n for n in nodes if n.attrs.get("id") == "shell-live-region")
        self.assertEqual(shell_live.attrs.get("role"), "status")
        self.assertEqual(shell_live.attrs.get("aria-atomic"), "true")
        self.assertIn("visually-hidden", shell_live.attrs.get("class", ""))
        self.assertEqual(shell_live.all_text(), "", "shell live region starts empty")
        filter_live = next(n for n in nodes if n.attrs.get("id") == "a11y-filter-live")
        self.assertEqual(filter_live.attrs.get("role"), "status")
        self.assertEqual(filter_live.attrs.get("aria-live"), "polite")
        self.assertEqual(filter_live.all_text(), "", "filter live region starts empty")
        # Workflow demo semantics: skip link, table alternative, focusable skip target, dialog, controls.
        workflow_table = next(n for n in nodes if n.attrs.get("id") == "workflow-task-table")
        self.assertEqual(workflow_table.attrs.get("role"), "grid")
        self.assertEqual(workflow_table.attrs.get("tabindex"), "-1")
        self.assertEqual(workflow_table.attrs.get("data-skip-target"), "true")
        self.assertIn("aria-rowcount", workflow_table.attrs)
        self.assertIn("aria-describedby", workflow_table.attrs)
        table_descendants = workflow_table.descendants()
        self.assertTrue(any(n.tag == "caption" for n in table_descendants))
        self.assertGreaterEqual(sum(1 for n in table_descendants if n.tag == "th" and n.attrs.get("scope") == "col"), 4)
        self.assertGreaterEqual(sum(1 for n in table_descendants if n.tag == "th" and n.attrs.get("scope") == "row"), 2)
        rows = [n for n in table_descendants if n.attrs.get("data-role") == "workflow-task-row"]
        self.assertGreaterEqual(len(rows), 2)
        self.assertEqual(rows[0].attrs.get("tabindex"), "0")
        self.assertEqual(rows[1].attrs.get("tabindex"), "-1")
        skip_table = next(n for n in nodes if n.attrs.get("data-role") == "workflow-table-link")
        self.assertEqual(skip_table.attrs.get("href"), "#workflow-task-table")
        self.assertEqual(skip_table.attrs.get("class", "").find("wf-table-link") >= 0, True)
        for node in nodes:
            if node.tag == "table":
                self.assertNotIn("display:none", node.attrs.get("style", "").replace(" ", ""))
        dialog_nodes = [n for n in nodes if n.tag == "section" and n.attrs.get("role") == "dialog"]
        self.assertEqual(len(dialog_nodes), 1, "one drawer dialog markup demo")
        dialog = dialog_nodes[0]
        self.assertEqual(dialog.attrs.get("aria-modal"), "true")
        self.assertIn("hidden", dialog.attrs)
        self.assertIn(dialog.attrs.get("aria-labelledby", ""), ids)
        self.assertIn(dialog.attrs.get("aria-describedby", ""), ids)
        dialog_desc = dialog.descendants()
        self.assertTrue(any(n.attrs.get("data-role") == "drawer-loading" and n.attrs.get("role") == "status" for n in dialog_desc))
        self.assertTrue(any(n.attrs.get("data-role") == "drawer-error" and n.attrs.get("role") == "alert" for n in dialog_desc))
        self.assertTrue(any(n.attrs.get("data-role") == "drawer-retry" for n in dialog_desc))
        self.assertTrue(any(n.attrs.get("data-role") == "drawer-close" for n in dialog_desc))
        self.assertTrue(any(n.attrs.get("data-role") == "viewport-control" for n in nodes))
        self.assertTrue(any(n.attrs.get("data-role") == "collapse-control" for n in nodes))
        self.assertTrue(any(n.attrs.get("data-role") == "dag-node" for n in nodes))
        self.assertTrue(any(n.attrs.get("data-role") == "document-content" for n in nodes))
        # Legend/non-color/limitation content and walkthrough coverage.
        for state in PHASE3_FRESHNESS_STATES:
            self.assertIn(f'data-legend-key="{state}"', raw)
        for phrase in (
            "Project switcher",
            "Project views",
            "Workflow filters",
            "DAG node / table selection",
            "Task drawer loading/error/retry",
            "Escape and focus return",
            "Zoom/pan/fit/reset",
            "Collapse/expand",
            "SSE status",
            "Documents",
            "320px",
            "200% zoom",
            "ACTIVE means fresh evidence within the active time window, not proven process liveness",
            "IN_PROGRESS alone never implies ACTIVE",
            "not provider-side attestation",
            "orchestration/orchctl.py",
            "not proof of parallel execution",
            "Ownership mode serializes shared-tree writers",
        ):
            self.assertIn(phrase, raw)
        # Malicious payload sample is inert escaped text, never live DOM.
        self.assertIn("&lt;script&gt;alert(\"xss\")&lt;/script&gt;", raw)
        self.assertIn("onerror&#61;", raw)
        self.assertIn("javascript:alert(1)", raw)
        self.assertNotIn("<img", lower)
        self.assertNotIn("<iframe", lower)
        self.assertNotIn("<form", lower)
        sample_node = next(n for n in nodes if n.attrs.get("data-role") == "malicious-payload-sample")
        sample_text = sample_node.all_text()
        for token in ("<script>alert(\"xss\")</script>", "<iframe", "javascript:alert(1)", "data:text/html", "vbscript:msgbox(1)", "file:///etc/passwd", "onerror=", "onclick="):
            self.assertIn(token, sample_text, f"escaped payload sample missing inert text {token!r}")
        # No test harness unsafe sinks in inline data or attributes.
        self.assertNotIn("innerHTML", raw)

    def test_12_harness_conventions_match_restricted_harness(self) -> None:
        # The harness must be servable by the restricted allowlist harness.
        harness_server = REPO_ROOT / "dashboard" / "tests" / "frontend" / "run_browser_harness.py"
        self.assertTrue(harness_server.is_file())
        server_text = _read(harness_server)
        self.assertIn('LOOPBACK_BIND_HOSTS = ("127.0.0.1", "::1")', server_text)
        self.assertIn('ALLOWED_METHODS = ("GET", "HEAD")', server_text)
        self.assertIn('if normalized_path.startswith("/frontend/"):', server_text)
        self.assertIn("browser_harness.html", server_text)
        self.assertIn("testkit.mjs", _read(HARNESS_PATH))
        self.assertTrue(HARNESS_PATH.is_file())


# --------------------------------------------------------------------------- real browser checks

_FOCUS_DESCRIPTOR_JS = """(() => {
  const el = document.activeElement;
  if (!el) return null;
  const cls = typeof el.className === "string" ? el.className : (el.getAttribute && el.getAttribute("class")) || "";
  return {
    tag: el.tagName.toLowerCase(),
    id: el.id || "",
    role: (el.getAttribute && el.getAttribute("data-role")) || "",
    cls: cls.split(/\\s+/).filter(Boolean).slice(0, 3).join("."),
    name: ((el.getAttribute && (el.getAttribute("aria-label") || el.getAttribute("data-task-id"))) || el.textContent || "")
      .replace(/\\s+/g, " ").trim().slice(0, 80),
    taskId: (el.getAttribute && el.getAttribute("data-task-id")) || "",
    zoom: (el.getAttribute && el.getAttribute("data-zoom")) || "",
  };
})()"""

_MODE_BROWSER_JS = r"""
(() => {
  const PROJECT_ID = __PROJECT_ID__;
  const results = [];
  const metrics = {};
  const record = (name, ok, detail = "") => {
    results.push({ name, ok: Boolean(ok), detail: String(detail).slice(0, 900) });
    return Boolean(ok);
  };
  const qsa = (selector, root = document) => Array.from(root.querySelectorAll(selector));
  const textOf = (el) => (el ? String(el.textContent || "").replace(/\s+/g, " ").trim() : "");
  const tagOf = (el) => (el && el.tagName ? el.tagName.toLowerCase() : "");
  const visible = (el) => {
    if (!el) return false;
    if (el.closest && el.closest("[hidden]")) return false;
    const style = getComputedStyle(el);
    if (style.display === "none" || style.visibility === "hidden") return false;
    return Boolean((el.getClientRects && el.getClientRects().length > 0) || (el.getBoundingClientRect && el.getBoundingClientRect().width > 0));
  };
  const accessibleName = (el) => {
    const aria = (el.getAttribute && (el.getAttribute("aria-label") || "")).trim();
    if (aria) return aria;
    const labelledby = (el.getAttribute && (el.getAttribute("aria-labelledby") || "")).trim();
    if (labelledby) {
      const joined = labelledby.split(/\s+/).map((id) => textOf(document.getElementById(id))).filter(Boolean).join(" ");
      if (joined) return joined;
    }
    if (el.tagName === "INPUT" || el.tagName === "SELECT" || el.tagName === "TEXTAREA") {
      const id = el.id;
      const label = id ? document.querySelector(`label[for="${CSS.escape(id)}"]`) : null;
      if (label && textOf(label)) return textOf(label);
    }
    const text = textOf(el);
    if (text) return text;
    const title = (el.getAttribute && el.getAttribute("title") || "").trim();
    if (title) return title;
    const img = el.querySelector && el.querySelector("img[alt]");
    if (img && img.getAttribute("alt")) return img.getAttribute("alt");
    return "";
  };
  const parseColor = (value) => {
    const raw = String(value || "").trim();
    if (raw.startsWith("#")) {
      const hex = raw.slice(1);
      const full = hex.length === 3 ? hex.split("").map((c) => c + c).join("") : hex;
      if (/^[0-9a-f]{6}$/i.test(full)) {
        return { r: parseInt(full.slice(0, 2), 16), g: parseInt(full.slice(2, 4), 16), b: parseInt(full.slice(4, 6), 16), a: 1 };
      }
    }
    const match = raw.match(/rgba?\(([^)]+)\)/i);
    if (!match) return null;
    const parts = match[1].split(",").map((part) => parseFloat(part.trim()));
    if (parts.length < 3 || parts.slice(0, 3).some((v) => !Number.isFinite(v))) return null;
    const alpha = parts.length >= 4 && Number.isFinite(parts[3]) ? parts[3] : 1;
    return { r: parts[0], g: parts[1], b: parts[2], a: alpha };
  };
  const blend = (top, bottom) => ({
    r: top.r * top.a + bottom.r * (1 - top.a),
    g: top.g * top.a + bottom.g * (1 - top.a),
    b: top.b * top.a + bottom.b * (1 - top.a),
    a: 1,
  });
  const relativeLuminance = (color) => {
    const convert = (channel) => {
      const srgb = channel / 255;
      return srgb <= 0.04045 ? srgb / 12.92 : Math.pow((srgb + 0.055) / 1.055, 2.4);
    };
    return 0.2126 * convert(color.r) + 0.7152 * convert(color.g) + 0.0722 * convert(color.b);
  };
  const contrastRatio = (foreground, background) => {
    const a = relativeLuminance(foreground);
    const b = relativeLuminance(background);
    const lighter = Math.max(a, b);
    const darker = Math.min(a, b);
    return (lighter + 0.05) / (darker + 0.05);
  };
  const effectiveBackground = (element) => {
    let node = element;
    const pending = [];
    while (node && node.nodeType === 1) {
      const color = parseColor(getComputedStyle(node).backgroundColor);
      if (color) {
        if (color.a >= 0.999) {
          let result = color;
          for (let index = pending.length - 1; index >= 0; index -= 1) result = blend(pending[index], result);
          return result;
        }
        if (color.a > 0) pending.push(color);
      }
      node = node.parentElement;
    }
    let result = { r: 255, g: 255, b: 255, a: 1 };
    for (let index = pending.length - 1; index >= 0; index -= 1) result = blend(pending[index], result);
    return result;
  };

  const shell = document.querySelector("[data-role='app-shell']");
  const view = document.querySelector("#view-root [data-role='workflow-view']");
  const main = document.getElementById("main-content");
  const header = document.querySelector("header.app-header");
  const footer = document.querySelector("footer.app-footer");
  const skip = document.querySelector("a.skip-link[href='#main-content']");
  record(
    "shell.landmarks_and_skip",
    Boolean(shell && view && main && header && footer && skip)
      && main.getAttribute("tabindex") === "-1"
      && Boolean(document.querySelector("nav[aria-label='Project switcher']"))
      && Boolean(document.querySelector("nav[aria-label='Project views']")),
    [shell, view, main, header, footer, skip].map(Boolean).join(",")
  );
  if (!view) {
    return { results, metrics };
  }

  const docHeadings = qsa("h1,h2,h3,h4,h5,h6", document)
    .filter((h) => !h.closest("[hidden]") && textOf(h))
    .map((h) => ({ level: Number(h.tagName.slice(1)), text: textOf(h).slice(0, 50) }));
  const viewHeadings = qsa("h1,h2,h3,h4,h5,h6", view)
    .filter((h) => !h.closest("[hidden]") && textOf(h))
    .map((h) => ({ level: Number(h.tagName.slice(1)), text: textOf(h).slice(0, 50) }));
  const headingProblems = [];
  if (!viewHeadings.length) headingProblems.push("no view headings");
  if (viewHeadings.length && viewHeadings[0].level !== 2) headingProblems.push(`first view heading h${viewHeadings[0].level}`);
  if (viewHeadings.some((h) => h.level === 1)) headingProblems.push("unexpected h1 in view");
  for (let i = 1; i < viewHeadings.length; i += 1) {
    if (viewHeadings[i].level > viewHeadings[i - 1].level + 1) {
      headingProblems.push(`skip h${viewHeadings[i - 1].level}->h${viewHeadings[i].level}`);
    }
  }
  const h1Count = docHeadings.filter((h) => h.level === 1).length;
  if (h1Count !== 1) headingProblems.push(`document h1 count ${h1Count}`);
  record("workflow.heading_outline", headingProblems.length === 0, headingProblems.slice(0, 5).join("; ") || `view=${viewHeadings.length} doc=${docHeadings.length}`);
  const labelledBy = view.getAttribute("aria-labelledby") || "";
  record(
    "workflow.view_labelled",
    Boolean(labelledBy) && Boolean(document.getElementById(labelledBy)) && /workflow/i.test(textOf(document.getElementById(labelledBy))),
    `labelledby=${labelledBy}`
  );

  const regionProblems = [];
  for (const el of qsa("nav, [role='region'], [role='search'], [role='toolbar']", document)) {
    if (!visible(el)) continue;
    const name = (el.getAttribute("aria-label") || "").trim() || (el.getAttribute("aria-labelledby") || "").trim();
    if (!name) regionProblems.push(`${tagOf(el)}.${(el.getAttribute("data-role") || "")}`);
    for (const id of (el.getAttribute("aria-labelledby") || "").split(/\s+/).filter(Boolean)) {
      if (!document.getElementById(id)) regionProblems.push(`missing #${id}`);
    }
  }
  record("workflow.regions_labelled", regionProblems.length === 0, regionProblems.slice(0, 5).join("; ") || "all visible regions/navs/toolbars labelled");

  const controlProblems = [];
  for (const el of qsa("a[href], button, input, select, summary", view)) {
    if (!visible(el)) continue;
    if (!accessibleName(el)) controlProblems.push(`${tagOf(el)}.${(el.getAttribute("data-role") || "")}`);
  }
  const nodes = qsa("[data-role='dag-node']", view);
  const nodeLabelProblems = nodes.filter((n) => !((n.getAttribute("aria-label") || "").trim())).length;
  if (nodeLabelProblems) controlProblems.push(`${nodeLabelProblems} unlabelled dag nodes`);
  if (!nodes.length) controlProblems.push("no dag nodes");
  record("workflow.labels_and_controls", controlProblems.length === 0, controlProblems.slice(0, 6).join("; ") || `nodes=${nodes.length}`);

  const table = view.querySelector("#workflow-task-table");
  const rows = qsa("[data-role='workflow-task-row']", view);
  const waveTable = view.querySelector("[data-role='workflow-wave-table']");
  const totalRows = Number(table ? table.getAttribute("data-total-rows") : -1);
  const tableOk = Boolean(table)
    && getComputedStyle(table).display !== "none"
    && table.getAttribute("role") === "grid"
    && Boolean(table.querySelector("caption"))
    && qsa("th[scope='col']", table).length >= 8
    && rows.length > 0
    && rows.length <= 20
    && Number(table.getAttribute("aria-rowcount")) === totalRows + 1
    && Boolean(waveTable)
    && getComputedStyle(waveTable).display !== "none";
  record("workflow.table_alternative", tableOk, `rows=${rows.length} total=${totalRows} rowcount=${table ? table.getAttribute("aria-rowcount") : "missing"} waveTable=${Boolean(waveTable)}`);
  const rangeText = textOf(view.querySelector("[data-role='task-table-range']"));
  const pagerOk = Boolean(view.querySelector("[data-role='task-table-page-next']"))
    && Boolean(view.querySelector("[data-role='task-table-page-prev']"))
    && /of 300/.test(rangeText || "") || totalRows !== 300;
  record("workflow.pager_semantics", pagerOk, `range="${rangeText}" total=${totalRows}`);
  const skipLink = view.querySelector("[data-role='workflow-table-link']");
  let tableFocusable = false;
  if (table) {
    table.focus();
    tableFocusable = document.activeElement === table;
    if (typeof table.blur === "function") table.blur();
  }
  record(
    "workflow.skip_target_focusable",
    Boolean(skipLink)
      && skipLink.getAttribute("href") === "#workflow-task-table"
      && Boolean(table)
      && table.getAttribute("tabindex") === "-1"
      && table.getAttribute("data-skip-target") === "true"
      && tableFocusable,
    `href=${skipLink ? skipLink.getAttribute("href") : "missing"} focusable=${tableFocusable}`
  );

  const graphRegion = view.querySelector("[data-role='workflow-graph-region']");
  const graphDomCount = graphRegion ? 1 + qsa("*", graphRegion).length : 0;
  const tableHost = view.querySelector("[data-role='workflow-table-host']");
  const tableHostCount = tableHost ? 1 + qsa("*", tableHost).length : 0;
  metrics.graphDomElements = graphDomCount;
  metrics.tableHostElements = tableHostCount;
  metrics.renderedTaskRows = rows.length;
  record("workflow.dom_caps", graphDomCount > 0 && graphDomCount <= 1200 && tableHostCount <= 3000, `graph=${graphDomCount} tableHost=${tableHostCount}`);

  const docEl = document.documentElement;
  const bodyEl = document.body;
  const viewRect = view.getBoundingClientRect();
  const docOverflow = docEl.scrollWidth - docEl.clientWidth;
  const bodyOverflow = bodyEl.scrollWidth - bodyEl.clientWidth;
  metrics.reflow = { innerWidth: window.innerWidth, clientWidth: docEl.clientWidth, scrollWidth: docEl.scrollWidth, bodyScrollWidth: bodyEl.scrollWidth, viewWidth: Number(viewRect.width.toFixed(1)) };
  record(
    "workflow.reflow_no_horizontal_scroll",
    docOverflow <= 1 && bodyOverflow <= 1 && viewRect.width <= window.innerWidth + 1,
    `innerWidth=${window.innerWidth} docClient=${docEl.clientWidth} docScroll=${docEl.scrollWidth} bodyScroll=${bodyEl.scrollWidth} viewWidth=${viewRect.width.toFixed(1)}`
  );

  const targetBad = [];
  let targetChecked = 0;
  for (const el of qsa("a[href], button, input, select, summary, [tabindex='0']", view)) {
    if (el.closest && el.closest(".wf-graph-viewport svg")) continue;
    if (!visible(el)) continue;
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) continue;
    targetChecked += 1;
    if (rect.width < 23.5 || rect.height < 23.5) {
      targetBad.push(`${tagOf(el)}.${(el.getAttribute("data-role") || el.className || "")} ${rect.width.toFixed(1)}x${rect.height.toFixed(1)}`);
    }
  }
  metrics.targetChecked = targetChecked;
  record("workflow.target_sizes_html", targetBad.length === 0 && targetChecked > 0, `checked=${targetChecked}; ${targetBad.slice(0, 5).join("; ")}`);
  const nodeRects = nodes.map((n) => n.getBoundingClientRect());
  metrics.svgNodeTargets = {
    count: nodeRects.length,
    minWidth: nodeRects.length ? Number(Math.min(...nodeRects.map((r) => r.width)).toFixed(2)) : 0,
    minHeight: nodeRects.length ? Number(Math.min(...nodeRects.map((r) => r.height)).toFixed(2)) : 0,
  };

  const focusChecks = [];
  for (const [label, el] of [
    ["skip_link", skip],
    ["viewport_control", view.querySelector(".wf-viewport-control")],
    ["table_target", table],
  ]) {
    if (!el) continue;
    try {
      el.focus({ focusVisible: true });
    } catch (_error) {
      el.focus();
    }
    const style = getComputedStyle(el);
    const ok = el.matches(":focus-visible") && style.outlineStyle !== "none" && parseFloat(style.outlineWidth || "0") >= 2;
    focusChecks.push({ label, ok, outline: `${style.outlineStyle}/${style.outlineWidth}`, fv: el.matches(":focus-visible") });
  }
  record("workflow.focus_visible", focusChecks.length >= 3 && focusChecks.every((item) => item.ok), JSON.stringify(focusChecks));
  if (document.activeElement && typeof document.activeElement.blur === "function") document.activeElement.blur();

  const contrastSamples = [];
  const sampleSelectors = [
    ".wf-heading", ".wf-project-line", ".wf-section-heading", ".wf-section-note", ".wf-limitation",
    ".wf-legend-desc", ".wf-control", ".wf-viewport-control", ".wf-collapse-control",
    ".wf-filter-label", ".wf-filter-input", ".wf-filter-select", ".wf-table-caption",
    ".wf-th", ".wf-cell", ".status-badge", ".wf-gate-details", ".freshness-reason",
    ".freshness-evidence", ".freshness-limitation", ".wf-verified-limitation", ".wf-derived-limitation",
  ];
  for (const selector of sampleSelectors) {
    for (const el of qsa(selector, view).slice(0, 6)) {
      if (!visible(el)) continue;
      if (el.disabled === true || el.getAttribute("aria-disabled") === "true") continue;
      const style = getComputedStyle(el);
      const fg = parseColor(style.color);
      const bg = effectiveBackground(el);
      if (fg && bg) contrastSamples.push({ label: selector, ratio: contrastRatio(fg, bg) });
    }
  }
  const contrastFailures = contrastSamples.filter((s) => s.ratio < 4.5);
  const minContrast = contrastSamples.reduce((min, s) => Math.min(min, s.ratio), 99);
  metrics.contrastSamples = contrastSamples.length;
  metrics.contrastMin = Number(minContrast.toFixed(2));
  record(
    "workflow.contrast_text_aa",
    contrastSamples.length >= 15 && contrastFailures.length === 0,
    `samples=${contrastSamples.length} min=${minContrast.toFixed(2)} failures=${contrastFailures.slice(0, 4).map((s) => `${s.label}:${s.ratio.toFixed(2)}`).join("; ")}`
  );
  const rootStyle = getComputedStyle(document.documentElement);
  const focusColor = parseColor(rootStyle.getPropertyValue("--color-focus").trim());
  if (focusColor) {
    const surfaces = ["--color-bg", "--color-surface", "--color-surface-alt"]
      .map((name) => parseColor(rootStyle.getPropertyValue(name).trim()))
      .filter(Boolean);
    const ratios = surfaces.map((surface) => contrastRatio(focusColor, surface));
    record("workflow.contrast_focus_non_text", ratios.length > 0 && ratios.every((r) => r >= 3.0), ratios.map((r) => r.toFixed(2)).join(","));
  } else {
    record("workflow.contrast_focus_non_text", false, "unparsed focus token");
  }

  const viewText = textOf(view);
  const freshnessProblems = [];
  for (const phrase of [
    "not proven process liveness",
    "IN_PROGRESS alone never implies ACTIVE",
    "not provider-side attestation",
    "orchestration/orchctl.py",
    "not proof of parallel execution",
    "Ownership mode serializes shared-tree writers",
  ]) {
    if (!viewText.includes(phrase)) freshnessProblems.push(`missing phrase "${phrase}"`);
  }
  const legendStates = new Set(qsa("[data-freshness-state]", view).map((el) => el.getAttribute("data-freshness-state")));
  for (const state of ["ACTIVE", "WAITING", "IDLE", "COMPLETED", "FAILED", "BLOCKED", "REVIEWING", "STALE", "UNKNOWN"]) {
    if (!legendStates.has(state)) freshnessProblems.push(`missing legend state ${state}`);
  }
  for (const row of rows) {
    const state = row.getAttribute("data-freshness-state") || "";
    const cell = row.querySelector("[data-field='freshness']");
    const badge = cell ? cell.querySelector("[role='img'][aria-label]") : null;
    const aria = badge ? badge.getAttribute("aria-label") || "" : "";
    const cellText = cell ? textOf(cell) : "";
    if (!badge || !aria.includes("Freshness") || (state && !aria.includes(state))) freshnessProblems.push(`${row.getAttribute("data-task-id")}: badge aria`);
    if (!/Reason:/.test(cellText)) freshnessProblems.push(`${row.getAttribute("data-task-id")}: reason`);
    if (!/Last evidence:|No evidence timestamp/.test(cellText)) freshnessProblems.push(`${row.getAttribute("data-task-id")}: evidence`);
    if (!/not proven process liveness/.test(cellText)) freshnessProblems.push(`${row.getAttribute("data-task-id")}: limitation`);
  }
  for (const node of nodes.slice(0, 60)) {
    const aria = node.getAttribute("aria-label") || "";
    if (!/Freshness /.test(aria) || !/Reason:/.test(aria) || !/Last evidence:|No evidence timestamp/.test(aria) || !/not proven process liveness/.test(aria)) {
      freshnessProblems.push(`${node.getAttribute("data-task-id")}: node aria freshness`);
    }
  }
  record("workflow.freshness_noncolor_limitations", freshnessProblems.length === 0, freshnessProblems.slice(0, 6).join("; ") || `rows=${rows.length} nodes=${nodes.length}`);

  const bboxProblems = [];
  let bboxChecked = 0;
  let maxOverflow = 0;
  let worstTask = "";
  const labelByTask = new Map(qsa("[data-role='dag-node-label']", view).map((el) => [el.getAttribute("data-task-id"), el]));
  for (const node of nodes) {
    const taskId = node.getAttribute("data-task-id");
    const label = labelByTask.get(taskId);
    if (!label) continue;
    const rectX = Number(node.getAttribute("x"));
    const rectW = Number(node.getAttribute("width"));
    const labelX = Number(label.getAttribute("x"));
    const box = label.getBBox();
    bboxChecked += 1;
    const overflow = Math.max(labelX + box.width - (rectX + rectW), rectX - labelX);
    if (overflow > maxOverflow) {
      maxOverflow = overflow;
      worstTask = taskId;
    }
    if (overflow > 0.75) bboxProblems.push(`${taskId}:${overflow.toFixed(1)}`);
  }
  metrics.dagLabelBBox = { checked: bboxChecked, maxOverflow: Number(maxOverflow.toFixed(2)), worstTask };
  record(
    "workflow.dag_label_bbox_fit",
    bboxChecked > 0 && bboxProblems.length === 0,
    `checked=${bboxChecked} maxOverflow=${maxOverflow.toFixed(2)} worst=${worstTask} ${bboxProblems.slice(0, 5).join("; ")}`
  );

  const resources = performance.getEntriesByType("resource").map((entry) => entry.name);
  const foreign = resources.filter((url) => {
    try {
      return new URL(url, location.href).origin !== location.origin;
    } catch (_error) {
      return true;
    }
  });
  const externalElements = qsa("script[src], link[href], img[src], iframe[src]").filter((el) => {
    try {
      return new URL(el.getAttribute("src") || el.getAttribute("href"), location.href).origin !== location.origin;
    } catch (_error) {
      return true;
    }
  });
  record("workflow.resources_same_origin", foreign.length === 0 && externalElements.length === 0 && resources.length > 0, `resources=${resources.length} foreign=${foreign.slice(0, 3).join(",")} externalEls=${externalElements.length}`);

  const shellLive = document.getElementById("shell-live-region");
  const selectionStatus = view.querySelector("[data-role='workflow-selection-status']");
  const filterLive = view.querySelector("[data-role='filter-live-region']");
  record(
    "workflow.aria_live_regions",
    Boolean(shellLive)
      && shellLive.getAttribute("role") === "status"
      && shellLive.getAttribute("aria-live") === "polite"
      && shellLive.getAttribute("aria-atomic") === "true"
      && shellLive.classList.contains("visually-hidden")
      && Boolean(selectionStatus)
      && selectionStatus.getAttribute("aria-live") === "polite"
      && Boolean(filterLive)
      && filterLive.getAttribute("aria-live") === "polite"
      && textOf(filterLive) === "",
    `shell=${Boolean(shellLive)} selection=${Boolean(selectionStatus)} filter=${Boolean(filterLive)}`
  );
  const connStatus = document.getElementById("connection-status");
  const connBanner = document.getElementById("connection-banner");
  const connBannerText = document.getElementById("connection-banner-text");
  const connState = connStatus ? connStatus.getAttribute("data-connection") || "" : "";
  const connStatusText = textOf(connStatus);
  const connBannerMessage = textOf(connBannerText);
  const connHidden = connBanner ? connBanner.hidden === true : true;
  let connOk = false;
  if (connState === "polling") {
    connOk = connStatusText.includes("Live updates via polling")
      && !connHidden
      && connBannerMessage === "Live stream unavailable; polling for updates automatically.";
  } else if (connState === "connected") {
    connOk = connStatusText.includes("Live updates connected") && connHidden && connBannerMessage === "";
  } else if (connState === "idle") {
    connOk = connStatusText.includes("Live updates idle") && connHidden && connBannerMessage === "";
  } else if (connState === "reconnecting") {
    connOk = connStatusText.includes("Live updates reconnecting") && !connHidden && /reconnecting/i.test(connBannerMessage);
  } else if (connState === "disconnected") {
    connOk = connStatusText.includes("Live updates disconnected") && !connHidden && /stale/i.test(connBannerMessage);
  }
  record(
    "workflow.connection_status_truthful",
    connOk,
    `state=${connState} status="${connStatusText.slice(0, 70)}" hidden=${connHidden} banner="${connBannerMessage.slice(0, 90)}"`
  );
  metrics.docHeadings = docHeadings.length;
  metrics.viewHeadings = viewHeadings.length;
  metrics.initialShellLiveText = textOf(shellLive);
  metrics.connectionState = connState;
  return { results, metrics };
})()
"""

_KEYBOARD_JS = r"""
(() => {
  const PROJECT_ID = __PROJECT_ID__;
  const results = [];
  const record = (name, ok, detail = "") => {
    results.push({ name, ok: Boolean(ok), detail: String(detail).slice(0, 900) });
    return Boolean(ok);
  };
  const qsa = (selector, root = document) => Array.from(root.querySelectorAll(selector));
  const view = document.querySelector("#view-root [data-role='workflow-view']");
  const hashBefore = location.hash;
  const skip = document.querySelector("a.skip-link[href='#main-content']");
  const main = document.getElementById("main-content");
  const skipTarget = view ? view.querySelector("[data-role='workflow-table-link']") : null;
  const table = view ? view.querySelector("#workflow-task-table") : null;
  if (!view || !skip || !main || !skipTarget || !table) {
    return { results: [{ name: "keyboard.setup", ok: false, detail: "missing shell/workflow elements" }], metrics: {} };
  }
  skipTarget.click();
  record(
    "keyboard.skip_graph_table_target_focus",
    document.activeElement === table && location.hash === hashBefore && table.className.includes("wf-table-row"),
    `active=${document.activeElement ? document.activeElement.id : "none"} hashUnchanged=${location.hash === hashBefore}`
  );
  return { results, metrics: { skipTaskId: "" } };
})()
"""

_KEYBOARD_STATE_JS = r"""
(() => {
  const el = document.activeElement;
  if (!el) return null;
  const cls = typeof el.className === "string" ? el.className : (el.getAttribute && el.getAttribute("class")) || "";
  return {
    tag: el.tagName.toLowerCase(),
    id: el.id || "",
    role: (el.getAttribute && el.getAttribute("data-role")) || "",
    cls: cls.split(/\s+/).filter(Boolean).slice(0, 4).join("."),
    taskId: (el.getAttribute && el.getAttribute("data-task-id")) || "",
    zoom: (el.closest ? (el.closest("svg") || el).getAttribute("data-zoom") || "" : ""),
    label: ((el.getAttribute && el.getAttribute("aria-label")) || el.textContent || "").replace(/\s+/g, " ").trim().slice(0, 80),
  };
})()
"""

_KEYBOARD_DOM_JS = r"""
(() => {
  const view = document.querySelector("#view-root [data-role='workflow-view']");
  if (!view) return null;
  const drawer = view.querySelector("[data-role='task-drawer']");
  const graphSection = view.querySelector("[data-role='workflow-graph-section']");
  const svg = view.querySelector("[data-role='workflow-graph-svg']");
  const table = view.querySelector("#workflow-task-table");
  const live = document.getElementById("shell-live-region");
  return {
    drawerPresent: Boolean(drawer),
    drawerHidden: drawer ? drawer.hidden === true : true,
    drawerOpenAttr: drawer ? drawer.getAttribute("data-drawer-open") : null,
    drawerRole: drawer ? drawer.getAttribute("role") : null,
    drawerModal: drawer ? drawer.getAttribute("aria-modal") : null,
    drawerLabelledby: drawer ? drawer.getAttribute("aria-labelledby") : null,
    drawerLabelledbyText: drawer && drawer.getAttribute("aria-labelledby") ? (document.getElementById(drawer.getAttribute("aria-labelledby")) || {}).textContent || "" : "",
    drawerDescribedby: drawer ? drawer.getAttribute("aria-describedby") : null,
    drawerDescribedbyExists: Boolean(drawer && drawer.getAttribute("aria-describedby") && document.getElementById(drawer.getAttribute("aria-describedby"))),
    drawerDetail: Boolean(view.querySelector("[data-role='drawer-detail']")),
    drawerLoading: Boolean(view.querySelector("[data-role='drawer-loading']")),
    drawerError: Boolean(view.querySelector("[data-role='drawer-error']")),
    drawerErrorText: (view.querySelector("[data-role='drawer-error']") || {}).textContent || "",
    graphInert: graphSection ? graphSection.getAttribute("inert") : null,
    graphAriaHidden: graphSection ? graphSection.getAttribute("aria-hidden") : null,
    graphZoom: svg ? svg.getAttribute("data-zoom") : null,
    graphSemantic: svg ? svg.getAttribute("data-semantic-zoom") : null,
    openedTaskId: svg ? svg.getAttribute("data-selected-task") : null,
    activePressed: view.querySelectorAll("[data-role='dag-node'][aria-pressed='true']").length,
    selectedRows: view.querySelectorAll("[data-role='workflow-task-row'][aria-selected='true']").length,
    tablePageIndex: table ? table.getAttribute("data-page-index") : null,
    tableTotalRows: table ? Number(table.getAttribute("data-total-rows")) : 0,
    rangeText: ((view.querySelector("[data-role='task-table-range']") || {}).textContent || "").replace(/\s+/g, " ").trim(),
    ariaRowindex: Array.from(view.querySelectorAll("[data-role='workflow-task-row']")).slice(0, 3).map((r) => r.getAttribute("aria-rowindex")),
    liveText: live ? String(live.textContent || "") : "",
    dropped: (() => { try { const s = globalThis.__dashboardShellApp.getAnnouncementSnapshot(); return s.dropped; } catch (_e) { return null; } })(),
    hash: location.hash,
  };
})()
"""

_KEYBOARD_READY_JS = r"""
(() => {
  const view = document.querySelector("#view-root [data-role='workflow-view']");
  if (!view) return false;
  const nodes = view.querySelectorAll("[data-role='dag-node']").length;
  const rows = view.querySelectorAll("[data-role='workflow-task-row']").length;
  return nodes > 0 && rows > 0 && view.getAttribute("aria-busy") !== "true";
})()
"""

_DRAWER_WAIT_JS = r"""
(() => {
  const view = document.querySelector("#view-root [data-role='workflow-view']");
  if (!view) return false;
  const drawer = view.querySelector("[data-role='task-drawer']");
  return Boolean(drawer && !drawer.hidden && view.querySelector("[data-role='drawer-detail']"));
})()
"""

_DRAWER_CLOSED_JS = r"""
(() => {
  const view = document.querySelector("#view-root [data-role='workflow-view']");
  if (!view) return true;
  const drawer = view.querySelector("[data-role='task-drawer']");
  return !drawer || drawer.hidden === true;
})()
"""

_PAYLOAD_REAL_DOM_JS = r"""
(async () => {
  const payload = [
    '<script>alert("xss")</script>',
    '<img src=x onerror="alert(1)">',
    '<iframe src="javascript:alert(1)"></iframe>',
    'javascript:alert(1)',
    'data:text/html,<script>alert(2)</script>',
    'vbscript:msgbox(1)',
    'file:///etc/passwd',
    '<a href="javascript:alert(3)" onclick="alert(4)">link</a>',
  ].join(' ');
  const wf = await import('/static/js/views/workflow.mjs');
  const container = document.createElement('div');
  container.setAttribute('data-role', 'a11y-payload-host');
  document.body.appendChild(container);
  const finding = {
    id: 'F-1', review_id: 'RV-1', severity: 'High', category: 'ux',
    description: 'Finding description ' + payload, evidence: 'x', component: 'T-1 ' + payload,
    fix: 'Fix ' + payload, acceptance: 'Accept ' + payload, status: 'OPEN', resolution: null, resolved_at: null,
  };
  const review = {
    id: 'RV-1', phase: 'execution', reviewer: 'code-reviewer', dimension: 'code', verdict: 'FAIL',
    summary: 'Review summary ' + payload, file: 'REVIEWS/execution/code-review.json',
    created_at: '2026-12-30T12:04:00+00:00', plan_version: 1, wave: 'W1', wave_generation: 1, round: 1,
    findings: [finding],
  };
  const workflow = {
    project_id: 'payload-project', stage: 'EXECUTING', plan_version: 1, approved_plan_version: 1,
    current_wave: 'W1', has_plan: true, plan_status: 'LOADED', empty_message: null, wave_order: ['W1'],
    nodes: [{
      id: 'T-1', title: 'Title ' + payload, objective: 'Objective ' + payload, wave: 'W1', status: 'IN_PROGRESS',
      freshness: { state: 'ACTIVE', reason: 'fresh_evidence_within_active_ttl', evidence_at: '2026-12-30T12:04:52+00:00', thresholds: { active_ttl_seconds: 120, stale_ttl_seconds: 600 } },
      agent_profile: 'frontend-engineer', agent: 'frontend-engineer',
      assignment_override: { from: 'a', to: 'b', reason: 'Override ' + payload },
      model: 'provider/model#default', model_lock_version: 1, model_verification: 'VERIFIED',
      complexity: 'medium', risk: 'medium', owned_paths: ['generated/' + payload + '/x.js'],
      depends_on: [], dependents: [], testing_required: true, review_required: true, attempts: 1,
      started_at: null, completed_at: null,
      review_gate_summary: { wave_id: 'W1', gate_status: 'PENDING', required_dimensions: ['code'], missing_dimensions: ['code'], failed_dimensions: [], effective_open_blocking_findings_count: 0 },
    }],
    edges: [], wave_edges: [],
    waves: [{
      id: 'W1', objective: 'Wave ' + payload, status: 'IN_PROGRESS', depends_on: [], task_ids: ['T-1'], generation: 1,
      plan_review_gates: ['code'], required_dimensions: ['code'],
      gate_summary: { gate_status: 'PENDING', required_dimensions: ['code'], missing_dimensions: ['code'], failed_dimensions: [], effective_open_blocking_findings_count: 0 },
      is_current: true, started_at: null, accepted_at: null,
      agent_assignment_summary: { by_agent: {}, by_profile: {}, overrides: 0 },
    }],
    agent_assignments: [],
    freshness_summary: { evaluated_at: '2026-12-30T12:05:00+00:00', thresholds: { active_ttl_seconds: 120, stale_ttl_seconds: 600 }, total_tasks: 1, counts: { ACTIVE: 1, WAITING: 0, IDLE: 0, COMPLETED: 0, FAILED: 0, BLOCKED: 0, REVIEWING: 0, STALE: 0, UNKNOWN: 0 } },
    derived: true, authority_note: 'Derived view.',
  };
  const reviews = {
    project_id: 'payload-project', reviews: [review], review_count: 1,
    gate_summary: { planning: { gate_status: 'PENDING', missing_dimensions: [], failed_dimensions: [], effective_open_blocking_findings_count: 0 }, execution: [], final: { gate_status: 'PENDING', missing_dimensions: [], failed_dimensions: [], effective_open_blocking_findings_count: 0 } },
    derived: true, authoritative: false, authority_note: 'Derived view.', blocking_severities: ['Blocker', 'High', 'Mid'],
  };
  const detail = {
    id: 'T-1', title: 'Task ' + payload, objective: 'Objective ' + payload, description: 'Description ' + payload,
    expected_output: 'Expected ' + payload, inputs: ['Input ' + payload], acceptance_criteria: ['Accept ' + payload],
    covers: ['FR-011'], owned_paths: ['generated/' + payload + '/x.js'], depends_on: [], dependents: [], wave: 'W1',
    agent_profile: 'frontend-engineer', agent: 'frontend-engineer',
    assignment_override: { from: 'a', to: 'b', reason: 'Override ' + payload },
    model: 'provider/model#default', model_lock_version: 1, model_verification: 'VERIFIED',
    complexity: 'high', risk: 'medium', testing_required: true, review_required: true, status: 'IN_PROGRESS',
    freshness: { state: 'ACTIVE', reason: 'fresh_evidence_within_active_ttl', evidence_at: '2026-12-30T12:04:52+00:00', thresholds: { active_ttl_seconds: 120, stale_ttl_seconds: 600 } },
    attempts: 1, started_at: null, completed_at: null,
    files_changed: ['generated/' + payload + '/x.js'], deliverables: ['generated/' + payload + '/x.js'],
    tests: [{ command: 'node --test ' + payload, exit_code: 0, summary: 'ok', output: 'output ' + payload }],
    failure: null, summary: 'Summary ' + payload,
    notes: { findings: ['Finding note ' + payload], risks: ['Risk ' + payload], assumptions: ['Assumption ' + payload], dependencies: ['Dep ' + payload], recommended_next_actions: ['Next ' + payload] },
    related_reviews: [review], related_findings: [finding], derived: true, authority_note: 'Derived view ' + payload,
  };
  const revision = 'sha256:' + 'c'.repeat(64);
  const apiGetEnvelope = async (path) => path.endsWith('/workflow')
    ? { ok: true, data: workflow, error: null, revision, status: 200 }
    : { ok: true, data: reviews, error: null, revision, status: 200 };
  const apiGet = async () => detail;
  const handle = await wf.mount(container, {
    projectId: 'payload-project', revision, apiGet, apiGetEnvelope,
    loadStylesheet: async () => null, viewportSize: { width: 960, height: 600 }, reducedMotion: true,
    viewState: {}, getViewState: () => ({}), updateViewState() {}, announce() { return true; },
  });
  await handle.selectTask('T-1');
  await new Promise((resolve) => setTimeout(resolve, 150));
  const all = Array.from(container.querySelectorAll('*'));
  const forbiddenTags = ['script', 'iframe', 'img', 'object', 'embed', 'style', 'link', 'meta', 'base', 'form'];
  const foundTags = [];
  for (const tag of forbiddenTags) {
    if (container.querySelector(tag)) foundTags.push(tag);
  }
  const badAttributes = [];
  const badUrls = [];
  const dangerousScheme = /(?:javascript|data|vbscript|file)\s*:/i;
  for (const el of all) {
    for (const attr of Array.from(el.attributes || [])) {
      const name = attr.name.toLowerCase();
      const value = String(attr.value || '');
      if (name.startsWith('on')) badAttributes.push(`${el.tagName}.${name}`);
      if (dangerousScheme.test(value) || /<script/i.test(value) || /https?:\/\//i.test(value) || value.startsWith('//')) {
        badAttributes.push(`${el.tagName}.${name}=${value.slice(0, 40)}`);
      }
      if (name === 'href' || name === 'src') {
        if (dangerousScheme.test(value) || !(value.startsWith('#') || value.startsWith('/'))) badUrls.push(`${el.tagName}.${name}=${value}`);
      }
    }
  }
  const anchors = Array.from(container.querySelectorAll('a[href]')).map((a) => a.getAttribute('href'));
  const badAnchors = anchors.filter((href) => !String(href).startsWith('#'));
  const text = String(container.textContent || '');
  const inertChecks = {
    script: text.includes('<script>alert("xss")</script>'),
    img: text.includes('<img src=x onerror="alert(1)">'),
    iframe: text.includes('<iframe src="javascript:alert(1)">'),
    javascript: text.includes('javascript:alert(1)'),
    data: text.includes('data:text/html,<script>alert(2)</script>'),
    vbscript: text.includes('vbscript:msgbox(1)'),
    file: text.includes('file:///etc/passwd'),
    drawer: Boolean(container.querySelector('[data-role="drawer-detail"]')),
    reviews: Boolean(container.querySelector('[data-role="workflow-finding"]')),
  };
  const missingInert = Object.entries(inertChecks).filter(([, ok]) => !ok).map(([key]) => key);
  const result = {
    forbiddenTags: foundTags,
    badAttributes: badAttributes.slice(0, 6),
    badUrls: badUrls.slice(0, 6),
    anchors,
    badAnchors,
    missingInert,
    allowedScripts: 0,
  };
  container.remove();
  return result;
})()
"""

_HARNESS_WAIT_JS = r"""
(() => {
  const body = document.body;
  const status = document.getElementById('harness-status');
  return {
    state: body ? body.dataset.harnessStatus || '' : '',
    statusText: status ? String(status.textContent || '').trim() : '',
    total: Number((document.getElementById('harness-total') || {}).textContent || 0),
    passed: Number((document.getElementById('harness-passed') || {}).textContent || 0),
    failed: Number((document.getElementById('harness-failed') || {}).textContent || 0),
  };
})()
"""

_HARNESS_DOM_JS = r"""
(() => {
  const results = [];
  const record = (name, ok, detail = "") => {
    results.push({ name, ok: Boolean(ok), detail: String(detail).slice(0, 900) });
    return Boolean(ok);
  };
  const qsa = (selector, root = document) => Array.from(root.querySelectorAll(selector));
  const textOf = (el) => (el ? String(el.textContent || '').replace(/\s+/g, ' ').trim() : '');
  const visible = (el) => {
    if (!el) return false;
    if (el.closest && el.closest('[hidden]')) return false;
    const style = getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden') return false;
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  };
  const parseColor = (value) => { /* not needed for contrast here */ return null; };
  const header = document.querySelector('header');
  const main = document.querySelector('main#main-content');
  const footer = document.querySelector('footer');
  const skip = document.querySelector('a.skip-link[href="#main-content"]');
  const navLabels = qsa('nav[aria-label]').map((n) => n.getAttribute('aria-label'));
  record(
    'harness.landmarks',
    Boolean(header && main && footer && skip)
      && main.getAttribute('tabindex') === '-1'
      && navLabels.includes('Project switcher')
      && navLabels.includes('Project views'),
    navLabels.join(',')
  );
  const headings = qsa('h1,h2,h3,h4,h5,h6').filter((h) => !h.closest('[hidden]') && textOf(h)).map((h) => Number(h.tagName.slice(1)));
  const headingProblems = [];
  if (!headings.length || headings[0] !== 1) headingProblems.push('first heading not h1');
  if (headings.filter((level) => level === 1).length !== 1) headingProblems.push('h1 count');
  for (let i = 1; i < headings.length; i += 1) {
    if (headings[i] > headings[i - 1] + 1) headingProblems.push(`h${headings[i - 1]}->h${headings[i]}`);
  }
  record('harness.heading_outline', headingProblems.length === 0, headingProblems.slice(0, 4).join('; ') || `${headings.length} headings`);
  const labelledProblems = [];
  const labelFor = new Map(qsa('label[for]').map((l) => [l.getAttribute('for'), textOf(l)]));
  for (const el of qsa('a[href], button, input, select, summary')) {
    if (!visible(el)) continue;
    const aria = (el.getAttribute('aria-label') || '').trim();
    const labelledby = (el.getAttribute('aria-labelledby') || '').trim();
    let name = aria;
    if (!name && labelledby) {
      name = labelledby.split(/\s+/).map((id) => textOf(document.getElementById(id))).filter(Boolean).join(' ').trim();
    }
    if (!name && (el.tagName === 'INPUT' || el.tagName === 'SELECT')) name = (labelFor.get(el.id) || '').trim();
    if (!name) name = textOf(el);
    if (!name) labelledProblems.push(`${el.tagName}.${el.id || el.className || ''}`);
  }
  record('harness.labelled_controls', labelledProblems.length === 0, labelledProblems.slice(0, 6).join('; ') || 'all visible controls labelled');
  const table = document.getElementById('workflow-task-table');
  record(
    'harness.table_alternative',
    Boolean(table)
      && getComputedStyle(table).display !== 'none'
      && table.getAttribute('role') === 'grid'
      && table.getAttribute('tabindex') === '-1'
      && Boolean(table.querySelector('caption'))
      && qsa('tr[data-role="workflow-task-row"]', table).length >= 2,
    table ? `rows=${qsa('tr[data-role="workflow-task-row"]', table).length}` : 'missing table'
  );
  const graphRegion = document.querySelector('[data-role="workflow-graph-region"]');
  const graphDom = graphRegion ? 1 + qsa('*', graphRegion).length : 0;
  record('harness.graph_demo_dom', graphDom > 0 && graphDom <= 1200, `graphDom=${graphDom}`);
  const dialog = document.querySelector('.wf-drawer-dialog');
  record(
    'harness.dialog_markup',
    Boolean(dialog)
      && dialog.getAttribute('role') === 'dialog'
      && dialog.getAttribute('aria-modal') === 'true'
      && Boolean(dialog.getAttribute('aria-labelledby') && document.getElementById(dialog.getAttribute('aria-labelledby')))
      && Boolean(dialog.getAttribute('aria-describedby') && document.getElementById(dialog.getAttribute('aria-describedby')))
      && dialog.hidden === true,
    dialog ? `role=${dialog.getAttribute('role')} hidden=${dialog.hidden}` : 'missing dialog'
  );
  const sample = document.querySelector('[data-role="malicious-payload-sample"]');
  const sampleText = textOf(sample);
  const liveBad = qsa('script').filter((s) => s.getAttribute('src') !== '/frontend/testkit.mjs');
  const dangerousTags = qsa('img, iframe, object, embed, form').length;
  const badAttrs = [];
  for (const el of qsa('*')) {
    for (const attr of Array.from(el.attributes || [])) {
      const name = attr.name.toLowerCase();
      const value = String(attr.value || '');
      if (name.startsWith('on')) badAttrs.push(`${el.tagName}.${name}`);
      if ((name === 'href' || name === 'src') && /^(?:javascript|data|vbscript|file)\s*:/i.test(value.trim())) badAttrs.push(`${el.tagName}.${name}`);
    }
  }
  record(
    'harness.malicious_payload_inert',
    sampleText.includes('<script>alert("xss")</script>')
      && sampleText.includes('<img src=x onerror="alert(1)">')
      && sampleText.includes('<iframe src="javascript:alert(1)"></iframe>')
      && sampleText.includes('javascript:alert(1)')
      && sampleText.includes('data:text/html')
      && sampleText.includes('vbscript:msgbox(1)')
      && sampleText.includes('file:///etc/passwd')
      && liveBad.length === 0
      && dangerousTags === 0
      && badAttrs.length === 0,
    `liveScripts=${liveBad.length} dangerousTags=${dangerousTags} badAttrs=${badAttrs.slice(0, 4).join('; ')}`
  );
  const resources = performance.getEntriesByType('resource').map((entry) => entry.name);
  const foreign = resources.filter((url) => {
    try { return new URL(url, location.href).origin !== location.origin; } catch (_e) { return true; }
  });
  record('harness.resources_same_origin', foreign.length === 0 && resources.length > 0, `resources=${resources.length} foreign=${foreign.slice(0, 3).join(',')}`);
  const targetBad = [];
  let targetChecked = 0;
  for (const el of qsa('a[href], button, input, select, summary')) {
    if (el.closest && el.closest('.wf-graph-viewport svg')) continue;
    if (!visible(el)) continue;
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) continue;
    targetChecked += 1;
    if (rect.width < 23.5 || rect.height < 23.5) targetBad.push(`${el.tagName}.${el.getAttribute('data-role') || el.className || ''} ${rect.width.toFixed(1)}x${rect.height.toFixed(1)}`);
  }
  record('harness.target_sizes', targetBad.length === 0 && targetChecked > 0, `checked=${targetChecked}; ${targetBad.slice(0, 5).join('; ')}`);
  const docEl = document.documentElement;
  const body = document.body;
  const mainRect = main ? main.getBoundingClientRect() : null;
  record(
    'harness.reflow_no_horizontal_scroll',
    docEl.scrollWidth - docEl.clientWidth <= 1
      && body.scrollWidth - body.clientWidth <= 1
      && (!mainRect || mainRect.width <= window.innerWidth + 1),
    `innerWidth=${window.innerWidth} doc=${docEl.clientWidth}/${docEl.scrollWidth} body=${body.clientWidth}/${body.scrollWidth}`
  );
  const resultsStatus = document.getElementById('harness-status');
  const resultsSummary = document.getElementById('harness-summary');
  record(
    'harness.results_regions',
    Boolean(resultsStatus)
      && resultsStatus.getAttribute('role') === 'status'
      && resultsStatus.getAttribute('aria-live') === 'polite'
      && Boolean(resultsSummary)
      && /PASS|FAIL/.test(textOf(resultsSummary) + textOf(resultsStatus)),
    `status="${textOf(resultsStatus).slice(0, 60)}" summary="${textOf(resultsSummary).slice(0, 60)}"`
  );
  const shellLive = document.getElementById('shell-live-region');
  record(
    'harness.live_region_polite_initial_suppressed',
    Boolean(shellLive)
      && shellLive.getAttribute('role') === 'status'
      && shellLive.getAttribute('aria-live') === 'polite'
      && shellLive.getAttribute('aria-atomic') === 'true'
      && shellLive.classList.contains('visually-hidden')
      && textOf(shellLive) === '',
    shellLive ? `role=${shellLive.getAttribute('role')} live=${shellLive.getAttribute('aria-live')}` : 'missing'
  );
  return { results, metrics: { targetChecked, totalControls: qsa('a[href], button, input, select, summary').length } };
})()
"""


class _ChromiumPage:
    """Minimal Chromium CDP page session (preinstalled binary only)."""

    def __init__(self, tmp_path: Path, name: str) -> None:
        self.tmp_path = tmp_path
        self.name = name
        self.proc: subprocess.Popen[bytes] | None = None
        self.ws: Any = None
        self.cdp: Any = None
        self.log_path = tmp_path / f"chromium-{name}.log"

    def __enter__(self) -> "_ChromiumPage":
        chromium = shutil.which("chromium")
        if not chromium:
            raise RuntimeError("chromium not available")
        profile = self.tmp_path / f"profile-{self.name}"
        profile.mkdir(parents=True, exist_ok=True)
        env = p2._child_process_env(home=str(self.tmp_path))
        with self.log_path.open("w", encoding="utf-8") as log_handle:
            self.proc = subprocess.Popen(
                [
                    chromium,
                    "--headless=new",
                    "--no-sandbox",
                    "--disable-gpu",
                    "--disable-dev-shm-usage",
                    "--disable-background-networking",
                    "--disable-component-update",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--disable-extensions",
                    "--disable-sync",
                    "--metrics-recording-only",
                    "--mute-audio",
                    "--no-proxy-server",
                    "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
                    "--remote-debugging-port=0",
                    f"--user-data-dir={profile}",
                    "about:blank",
                ],
                stdout=subprocess.DEVNULL,
                stderr=log_handle,
                env=env,
            )
        try:
            port_file = profile / "DevToolsActivePort"
            deadline = time.time() + 15
            while time.time() < deadline and not port_file.exists():
                if self.proc.poll() is not None:
                    break
                time.sleep(0.05)
            if not port_file.exists():
                raise RuntimeError(
                    f"chromium did not expose DevTools port: {self.log_path.read_text(encoding='utf-8', errors='replace')[:400]}"
                )
            devtools_port = int(port_file.read_text(encoding="utf-8").splitlines()[0])
            connection = http.client.HTTPConnection("127.0.0.1", devtools_port, timeout=10)
            connection.request("GET", "/json/list")
            response = connection.getresponse()
            targets = json.loads(response.read().decode("utf-8"))
            connection.close()
            page_target = next((t for t in targets if t.get("type") == "page"), None)
            if not page_target or not page_target.get("webSocketDebuggerUrl"):
                raise RuntimeError(f"no page target: {targets}")
            self.ws = p2.MinimalWebSocket(page_target["webSocketDebuggerUrl"])
            self.cdp = p2.CDPClient(self.ws)
            self.cdp.call("Page.enable")
            self.cdp.call("Runtime.enable")
            try:
                self.cdp.call("Page.bringToFront")
            except Exception:
                pass
            return self
        except Exception:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        if self.ws is not None:
            self.ws.close()
            self.ws = None
        if self.proc is not None:
            if self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    try:
                        self.proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        pass
            self.proc = None

    def set_viewport(self, width: int, height: int, scale: float = 1.0) -> None:
        self.cdp.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": width, "height": height, "deviceScaleFactor": scale, "mobile": False},
        )

    def navigate(self, url: str) -> None:
        self.cdp.call("Page.navigate", {"url": url})

    def evaluate(self, expression: str, *, await_promise: bool = False, timeout: float = 20.0) -> Any:
        return p2._cdp_evaluate(self.cdp, expression, await_promise=await_promise, timeout=timeout)

    def press_key(
        self,
        key: str,
        code: str,
        virtual_key: int,
        modifiers: int = 0,
        text: str | None = None,
    ) -> None:
        for event_type in ("keyDown", "keyUp"):
            params: dict[str, Any] = {
                "type": event_type,
                "key": key,
                "code": code,
                "windowsVirtualKeyCode": virtual_key,
                "nativeVirtualKeyCode": virtual_key,
                "modifiers": modifiers,
            }
            if event_type == "keyDown" and text is not None:
                params["text"] = text
            self.cdp.call("Input.dispatchKeyEvent", params)
        time.sleep(0.03)


def _wait_for(page: _ChromiumPage, expression: str, timeout: float = 30.0, interval: float = 0.1) -> Any:
    deadline = time.time() + timeout
    last: Any = None
    while time.time() < deadline:
        try:
            last = page.evaluate(expression, timeout=5.0)
        except Exception:
            last = None
        if last:
            return last
        time.sleep(interval)
    return last


def _run_served_shell_browser_checks() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Run real Chromium accessibility/keyboard/reflow checks against the served shell."""
    from dashboard.config import DashboardConfig
    from dashboard.http import create_server
    from dashboard.tests import fixtures

    results: list[dict[str, Any]] = []
    metadata: dict[str, Any] = {"modes": [], "keyboard": [], "payload": None}
    chromium = shutil.which("chromium")
    if not chromium:
        return results, metadata
    project_id = fixtures.LARGE_PROJECT_ID
    with tempfile.TemporaryDirectory(prefix="dashboard-phase3-a11y-") as tmp:
        tmp_path = Path(tmp)
        fixture_root = tmp_path / "repo"
        fixture_root.mkdir()
        fixtures.build_large_root(fixture_root)
        log_buffer = io.StringIO()
        server = create_server(
            DashboardConfig(
                data_root=fixture_root,
                static_root=STATIC_ROOT,
                port=0,
                host="127.0.0.1",
            ),
            log_stream=log_buffer,
        )
        serve_thread = threading.Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.05},
            name="phase3-a11y-dashboard-server",
            daemon=True,
        )
        serve_thread.start()
        base_url = server.loopback_url
        url = base_url + f"/#/projects/{project_id}/workflow"
        try:
            modes = p2._browser_modes()
            for mode in modes:
                page_name = f"served-{mode['name']}"
                with _ChromiumPage(tmp_path, page_name) as page:
                    page.set_viewport(mode["width"], mode["height"], mode["scale"])
                    page.navigate(url)
                    ready = _wait_for(
                        page,
                        "(() => { const app = globalThis.__dashboardShellApp; const view = document.querySelector('#view-root [data-role=\"workflow-view\"]'); return Boolean(app && app.getState && app.getState().started && view && view.getAttribute('aria-busy') !== 'true' && view.querySelectorAll('[data-role=\"dag-node\"]').length > 0 && view.querySelectorAll('[data-role=\"workflow-task-row\"]').length > 0); })()",
                        timeout=45.0,
                    )
                    if not ready:
                        body = ""
                        try:
                            body = str(page.evaluate("document.body ? document.body.innerText.slice(0, 500) : '<no body>'", timeout=5))
                        except Exception:
                            pass
                        results.append(
                            {
                                "name": f"browser.{mode['name']}.workflow.ready",
                                "ok": False,
                                "detail": f"timeout waiting for served workflow view: {body}",
                            }
                        )
                        continue
                    viewport = page.evaluate(
                        "({ innerWidth: window.innerWidth, innerHeight: window.innerHeight, dpr: window.devicePixelRatio, clientWidth: document.documentElement.clientWidth })"
                    )
                    results.append(
                        {
                            "name": f"browser.{mode['name']}.viewport",
                            "ok": int(viewport.get("innerWidth", -1)) == mode["expected_inner"]
                            and abs(float(viewport.get("dpr", 0)) - mode["scale"]) < 0.01,
                            "detail": json.dumps(viewport, sort_keys=True),
                        }
                    )
                    mode_result = page.evaluate(_MODE_BROWSER_JS.replace("__PROJECT_ID__", json.dumps(project_id)))
                    for item in mode_result.get("results", []):
                        results.append(
                            {
                                "name": f"browser.{mode['name']}.{item.get('name')}",
                                "ok": bool(item.get("ok")),
                                "detail": item.get("detail", ""),
                            }
                        )
                    metadata["modes"].append(
                        {
                            "name": mode["name"],
                            "viewport": viewport,
                            "metrics": mode_result.get("metrics", {}),
                        }
                    )
                    if mode["name"] == "desktop1280":
                        keyboard = _run_served_keyboard_checks(page, project_id, results)
                        metadata["keyboard"] = keyboard
                        payload = page.evaluate(_PAYLOAD_REAL_DOM_JS, await_promise=True, timeout=30.0)
                        metadata["payload"] = payload
                        results.append(
                            {
                                "name": "browser.desktop1280.payload.inert_text_no_live_dom_no_dangerous_href_no_external",
                                "ok": isinstance(payload, dict)
                                and not payload.get("forbiddenTags")
                                and not payload.get("badAttributes")
                                and not payload.get("badUrls")
                                and not payload.get("badAnchors")
                                and not payload.get("missingInert"),
                                "detail": json.dumps(payload, sort_keys=True)[:900] if isinstance(payload, dict) else str(payload),
                            }
                        )
        finally:
            try:
                server.shutdown()
            except Exception:
                pass
            try:
                serve_thread.join(timeout=5)
            except Exception:
                pass
            try:
                server.server_close()
            except Exception:
                pass
        metadata["server_events_log"] = [
            line.strip()
            for line in log_buffer.getvalue().splitlines()
            if "/events" in line
        ][:6]
    return results, metadata


def _run_served_keyboard_checks(
    page: _ChromiumPage, project_id: str, results: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    keyboard: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str) -> None:
        entry = {"name": f"browser.desktop1280.keyboard.{name}", "ok": bool(ok), "detail": detail}
        results.append(entry)
        keyboard.append(entry)

    def observe(name: str, detail: str) -> None:
        entry = {"name": f"browser.desktop1280.observe.{name}", "ok": True, "detail": detail}
        results.append(entry)
        keyboard.append(entry)

    def focus() -> dict[str, Any] | None:
        value = page.evaluate(_KEYBOARD_STATE_JS)
        return value if isinstance(value, dict) else None

    def reset_focus() -> None:
        page.evaluate(
            "(() => { const a = document.activeElement; if (a && typeof a.blur === 'function') a.blur(); document.body.setAttribute('tabindex', '-1'); if (document.body && typeof document.body.focus === 'function') document.body.focus({ preventScroll: true }); window.scrollTo(0, 0); return document.activeElement === document.body; })()"
        )
        time.sleep(0.06)

    # Allow the initial SSE connect/polling-fallback refresh to settle so the
    # keyboard walkthrough measures focus behavior without an in-flight refresh.
    time.sleep(2.5)
    observe(
        "connection_state_at_keyboard",
        json.dumps(
            page.evaluate(
                "(() => { const app = globalThis.__dashboardShellApp; return { connection: app ? app.getState().connectionState : null, resources: performance.getEntriesByType('resource').map((e) => e.name).filter((u) => /\\/events/.test(u)).length }; })()"
            ),
            sort_keys=True,
        ),
    )
    hash_before = page.evaluate("location.hash")
    # 1. First Tab is the visible skip link; Enter focuses main without route change.
    reset_focus()
    page.press_key("Tab", "Tab", 9)
    first = focus()
    add(
        "first_tab_skip_link",
        bool(first and first.get("tag") == "a" and "skip-link" in str(first.get("cls", ""))),
        json.dumps(first, sort_keys=True),
    )
    page.press_key("Enter", "Enter", 13)
    time.sleep(0.08)
    after_enter = focus()
    hash_after_skip = page.evaluate("location.hash")
    add(
        "skip_link_enter_focuses_main_preserves_route",
        bool(after_enter and after_enter.get("id") == "main-content")
        and hash_after_skip == hash_before,
        f"after={json.dumps(after_enter, sort_keys=True)} hashBefore={hash_before} hashAfter={hash_after_skip}",
    )
    # 2. In-view skip graph link focuses the schedule target and next Tab enters rows.
    skip_result = page.evaluate(_KEYBOARD_JS.replace("__PROJECT_ID__", json.dumps(project_id)))
    for item in skip_result.get("results", []):
        add(str(item.get("name", "skip")).split(".", 1)[-1], bool(item.get("ok")), item.get("detail", ""))
    page.press_key("Tab", "Tab", 9)
    time.sleep(0.08)
    next_tab = focus()
    add(
        "skip_table_next_tab_enters_first_row",
        bool(
            next_tab
            and next_tab.get("role") == "workflow-task-row"
            and page.evaluate("document.querySelector('#workflow-task-table') && document.querySelector('#workflow-task-table').getAttribute('tabindex')") == "-1"
        ),
        json.dumps(next_tab, sort_keys=True),
    )
    add(
        "skip_table_route_preserved",
        page.evaluate("location.hash") == hash_before,
        f"hash={page.evaluate('location.hash')}",
    )

    def tab_until(name: str, predicate_js: str, max_tabs: int = 60) -> int | None:
        for index in range(max_tabs):
            page.press_key("Tab", "Tab", 9)
            time.sleep(0.025)
            if page.evaluate(predicate_js):
                return index + 1
        return None

    # 2b. Keyboard-only filters: Tab through project switcher/tabs to search,
    # type a coalesced query, verify filtered table, then Tab to Clear all and Enter.
    reset_focus()
    filter_tabs = tab_until(
        "filter search",
        "Boolean(document.activeElement && document.activeElement.getAttribute('data-role') === 'filter-search' && document.activeElement.getAttribute('data-filter-key') === 'query')",
        max_tabs=40,
    )
    page.cdp.call("Input.insertText", {"text": "Fixture task T-300"})
    time.sleep(0.55)
    filter_state = page.evaluate(_KEYBOARD_DOM_JS)
    filter_rows = page.evaluate(
        "Array.from(document.querySelectorAll('#view-root [data-role=\"workflow-task-row\"]')).map((r) => r.getAttribute('data-task-id'))"
    )
    filter_counts = page.evaluate(
        "((document.querySelector('#view-root [data-role=\"filter-counts\"]') || {}).textContent || '').trim()"
    )
    filter_focus_after_typing = focus()
    add(
        "filters_keyboard_tab_search_coalesced_query_filters_graph_table",
        filter_tabs is not None
        and filter_rows == ["T-300"]
        and "1 of 300" in filter_counts
        and bool(filter_focus_after_typing and filter_focus_after_typing.get("role") == "filter-search"),
        f"tabs={filter_tabs} rows={filter_rows} counts={filter_counts!r} active={json.dumps(filter_focus_after_typing, sort_keys=True)[:220]}",
    )
    clear_tabs = tab_until(
        "clear all filters",
        "Boolean(document.activeElement && document.activeElement.getAttribute('data-role') === 'filter-clear-all')",
        max_tabs=20,
    )
    page.press_key("Enter", "Enter", 13, text="\r")
    time.sleep(0.25)
    cleared_rows = page.evaluate(
        "document.querySelectorAll('#view-root [data-role=\"workflow-task-row\"]').length"
    )
    cleared_counts = page.evaluate(
        "((document.querySelector('#view-root [data-role=\"filter-counts\"]') || {}).textContent || '').trim()"
    )
    cleared_focus = focus()
    add(
        "filters_keyboard_clear_all_restores_filters_focus_search",
        clear_tabs is not None
        and cleared_rows == 20
        and "300 tasks" in cleared_counts
        and bool(cleared_focus and cleared_focus.get("role") == "filter-search" and cleared_focus.get("label")),
        f"tabs={clear_tabs} rows={cleared_rows} counts={cleared_counts!r} active={json.dumps(cleared_focus, sort_keys=True)[:220]}",
    )

    # 2c. Keyboard-only collapse/expand via Tab + Enter.
    collapse_tabs = tab_until(
        "collapse control",
        "Boolean(document.activeElement && document.activeElement.getAttribute('data-role') === 'collapse-control')",
        max_tabs=40,
    )
    collapse_id = page.evaluate(
        "document.activeElement ? document.activeElement.getAttribute('data-wave-id') || document.activeElement.getAttribute('data-group-id') : null"
    )
    page.press_key("Enter", "Enter", 13, text="\r")
    time.sleep(0.25)
    collapsed = page.evaluate(
        "(() => { const view = document.querySelector('#view-root [data-role=\"workflow-view\"]'); const active = document.activeElement; const nodes = view ? view.querySelectorAll('[data-role=\"dag-node\"]').length : -1; return { nodes, role: active && active.getAttribute('data-role'), expanded: active && active.getAttribute('aria-expanded'), id: active ? active.getAttribute('data-wave-id') || active.getAttribute('data-group-id') : null }; })()"
    )
    page.press_key("Enter", "Enter", 13, text="\r")
    time.sleep(0.25)
    expanded = page.evaluate(
        "(() => { const view = document.querySelector('#view-root [data-role=\"workflow-view\"]'); const active = document.activeElement; const nodes = view ? view.querySelectorAll('[data-role=\"dag-node\"]').length : -1; return { nodes, role: active && active.getAttribute('data-role'), expanded: active && active.getAttribute('aria-expanded'), id: active ? active.getAttribute('data-wave-id') || active.getAttribute('data-group-id') : null }; })()"
    )
    add(
        "collapse_expand_keyboard_enter_updates_aria_and_restores_nodes",
        collapse_tabs is not None
        and collapsed.get("role") == "collapse-control"
        and collapsed.get("expanded") == "false"
        and collapsed.get("id") == collapse_id
        and 0 < collapsed.get("nodes", 301) < 300
        and expanded.get("role") == "collapse-control"
        and expanded.get("expanded") == "true"
        and expanded.get("id") == collapse_id
        and expanded.get("nodes") == 300,
        f"tabs={collapse_tabs} id={collapse_id} collapsed={json.dumps(collapsed, sort_keys=True)} expanded={json.dumps(expanded, sort_keys=True)}",
    )

    # 2d. Keyboard pan on the focused graph region (ArrowLeft changes pan, keeps focus).
    page.evaluate(
        "(() => { const region = document.querySelector('#view-root [data-role=\"workflow-graph-region\"]'); if (region) region.focus(); return Boolean(region); })()"
    )
    time.sleep(0.05)
    pan_before = page.evaluate(
        "(() => { const svg = document.querySelector('#view-root [data-role=\"workflow-graph-svg\"]'); return svg ? svg.getAttribute('data-pan-x') : null; })()"
    )
    page.press_key("ArrowRight", "ArrowRight", 39)
    time.sleep(0.12)
    pan_after = page.evaluate(
        "(() => { const svg = document.querySelector('#view-root [data-role=\"workflow-graph-svg\"]'); const active = document.activeElement; return { panX: svg ? svg.getAttribute('data-pan-x') : null, role: active && active.getAttribute('data-role') }; })()"
    )
    add(
        "graph_region_arrow_pan_keeps_focus_region",
        pan_before != pan_after.get("panX")
        and pan_after.get("role") == "workflow-graph-region",
        f"key=ArrowRight before={pan_before} after={json.dumps(pan_after, sort_keys=True)}",
    )

    # 3. Node-focused viewport shortcuts (+ =, - _, 0 R, F) preserve focus/selection/drawer.
    focus_node = page.evaluate(
        "(() => { const n = document.querySelector('#view-root [data-role=\"dag-node\"]'); if (!n) return null; n.focus(); return { taskId: n.getAttribute('data-task-id'), zoom: document.querySelector('[data-role=\"workflow-graph-svg\"]').getAttribute('data-zoom') }; })()"
    )
    task_id = (focus_node or {}).get("taskId")
    start_zoom = float((focus_node or {}).get("zoom") or 1)
    page.press_key("=", "Equal", 187)
    time.sleep(0.1)
    after_zoom = page.evaluate(_KEYBOARD_STATE_JS)
    zoom_after = float(after_zoom.get("zoom") or 1) if isinstance(after_zoom, dict) else 1
    add(
        "node_focus_equals_zooms_in_and_keeps_focus_node",
        bool(after_zoom and after_zoom.get("role") == "dag-node" and after_zoom.get("taskId") == task_id and zoom_after > start_zoom),
        f"taskId={task_id} startZoom={start_zoom} active={json.dumps(after_zoom, sort_keys=True)}",
    )
    page.press_key("0", "Digit0", 48)
    time.sleep(0.1)
    reset_state = page.evaluate(_KEYBOARD_DOM_JS)
    add(
        "node_focus_0_resets_zoom_keeps_selection_closed",
        bool(reset_state and float(reset_state.get("graphZoom") or 1) == 1.0 and reset_state.get("drawerHidden") is True),
        json.dumps(reset_state, sort_keys=True)[:500] if isinstance(reset_state, dict) else str(reset_state),
    )
    page.press_key("-", "Minus", 189)
    time.sleep(0.08)
    page.press_key("-", "Minus", 189)
    time.sleep(0.12)
    compact_state = page.evaluate(_KEYBOARD_DOM_JS)
    compact_focus = focus()
    add(
        "node_focus_minus_zooms_out_restores_node_focus_after_semantic_rebuild",
        bool(
            compact_state
            and float(compact_state.get("graphZoom") or 1) < 1.0
            and compact_state.get("graphSemantic") in ("compact", "overview")
            and compact_focus
            and compact_focus.get("role") == "dag-node"
            and compact_focus.get("taskId") == task_id
            and compact_state.get("drawerHidden") is True
        ),
        f"state={json.dumps(compact_state, sort_keys=True)[:400]} active={json.dumps(compact_focus, sort_keys=True)}",
    )
    page.press_key("R", "KeyR", 82)
    time.sleep(0.12)
    r_state = page.evaluate(_KEYBOARD_DOM_JS)
    r_focus = focus()
    add(
        "node_focus_R_resets_zoom_keeps_node_focus",
        bool(r_state and float(r_state.get("graphZoom") or 1) == 1.0 and r_focus and r_focus.get("role") == "dag-node" and r_focus.get("taskId") == task_id),
        f"state={json.dumps(r_state, sort_keys=True)[:300]} active={json.dumps(r_focus, sort_keys=True)}",
    )
    page.press_key("F", "KeyF", 70)
    time.sleep(0.12)
    f_state = page.evaluate(_KEYBOARD_DOM_JS)
    add(
        "node_focus_F_fits_within_bounds",
        bool(f_state and 0.25 <= float(f_state.get("graphZoom") or 0) <= 3.0),
        json.dumps(f_state, sort_keys=True)[:300] if isinstance(f_state, dict) else str(f_state),
    )
    page.press_key("0", "Digit0", 48)
    time.sleep(0.12)
    # Verify arrow keys remain owned by node navigation (no zoom change, focus moves node).
    arrow_start = page.evaluate(_KEYBOARD_DOM_JS)
    arrow_before_focus = focus()
    page.press_key("ArrowRight", "ArrowRight", 39)
    time.sleep(0.15)
    arrow_focus = focus()
    arrow_end = page.evaluate(_KEYBOARD_DOM_JS)
    before_task = (arrow_before_focus or {}).get("taskId")
    after_task = (arrow_focus or {}).get("taskId")
    add(
        "node_focus_arrow_moves_node_not_viewport_zoom",
        bool(
            arrow_focus
            and arrow_focus.get("role") == "dag-node"
            and before_task
            and after_task
            and after_task != before_task
            and arrow_start
            and arrow_end
            and arrow_start.get("graphZoom") == arrow_end.get("graphZoom")
        ),
        f"beforeTask={before_task} afterTask={after_task} beforeZoom={(arrow_start or {}).get('graphZoom')} afterZoom={(arrow_end or {}).get('graphZoom')} active={json.dumps(arrow_focus, sort_keys=True)[:220]}",
    )

    # 4. Drawer keyboard open -> dialog semantics/inert/focus -> Escape -> focus return.
    page.evaluate(
        "(() => { const row = document.querySelector('#view-root [data-role=\"workflow-task-row\"][tabindex=\"0\"]') || document.querySelector('#view-root [data-role=\"workflow-task-row\"]'); if (row) { row.focus(); } return row ? row.getAttribute('data-task-id') : null; })()"
    )
    time.sleep(0.06)
    opened_row = focus()
    page.press_key("Enter", "Enter", 13)
    drawer_ready = _wait_for(page, _DRAWER_WAIT_JS, timeout=15.0)
    time.sleep(0.08)
    drawer_open = page.evaluate(_KEYBOARD_DOM_JS)
    drawer_focus = focus()
    add(
        "drawer_enter_opens_modal_focus_close_and_inert_background",
        bool(
            drawer_ready
            and drawer_open
            and drawer_open.get("drawerRole") == "dialog"
            and drawer_open.get("drawerModal") == "true"
            and drawer_open.get("drawerLabelledby")
            and drawer_open.get("drawerDescribedbyExists")
            and drawer_open.get("drawerDetail")
            and drawer_focus
            and drawer_focus.get("role") == "drawer-close"
            and drawer_open.get("graphInert") == "true"
            and drawer_open.get("graphAriaHidden") == "true"
        ),
        f"open={json.dumps(drawer_open, sort_keys=True)[:500]} active={json.dumps(drawer_focus, sort_keys=True)}",
    )
    opened_task_id = (drawer_open or {}).get("openedTaskId") or (opened_row or {}).get("taskId")
    page.press_key("Escape", "Escape", 27)
    closed_ok = _wait_for(page, _DRAWER_CLOSED_JS, timeout=10.0)
    time.sleep(0.1)
    after_escape = page.evaluate(_KEYBOARD_DOM_JS)
    escape_focus = focus()
    add(
        "drawer_escape_closes_restores_inert_and_returns_focus_to_origin",
        bool(
            closed_ok
            and after_escape
            and after_escape.get("drawerHidden") is True
            and after_escape.get("graphInert") is None
            and escape_focus
            and escape_focus.get("role") == "workflow-task-row"
            and escape_focus.get("taskId") == opened_task_id
        ),
        f"state={json.dumps(after_escape, sort_keys=True)[:400]} active={json.dumps(escape_focus, sort_keys=True)}",
    )

    # 5. Pager activation/focus and aria-rowindex observation.
    page.evaluate(
        "(() => { const btn = document.querySelector('#view-root [data-role=\"task-table-page-next\"]'); if (btn) btn.focus(); return Boolean(btn); })()"
    )
    page.press_key("Enter", "Enter", 13, text="\r")
    time.sleep(0.15)
    pager_state = page.evaluate(_KEYBOARD_DOM_JS)
    pager_focus = focus()
    add(
        "pager_next_keyboard_page2_bounded_and_range_updated",
        bool(
            pager_state
            and pager_state.get("tablePageIndex") == "1"
            and "21-40 of 300" in str(pager_state.get("rangeText", ""))
        ),
        f"pageIndex={(pager_state or {}).get('tablePageIndex')} range={(pager_state or {}).get('rangeText')} active={json.dumps(pager_focus, sort_keys=True)[:220]}",
    )
    observe(
        "pager_focus_and_aria_rowindex",
        json.dumps(
            {
                "active": pager_focus,
                "ariaRowindex": (pager_state or {}).get("ariaRowindex"),
                "rangeText": (pager_state or {}).get("rangeText"),
            },
            sort_keys=True,
        ),
    )
    # Move to the last page and record focus disposition (known W6 Low observation).
    for _ in range(20):
        state = page.evaluate(_KEYBOARD_DOM_JS)
        if not state or state.get("tablePageIndex") == "14":
            break
        page.evaluate(
            "(() => { const btn = document.querySelector('#view-root [data-role=\"task-table-page-next\"]'); if (btn && btn.getAttribute('aria-disabled') !== 'true') { btn.focus(); btn.click(); } return true; })()"
        )
        time.sleep(0.06)
    last_page_state = page.evaluate(_KEYBOARD_DOM_JS)
    # Re-render last page with focus on next (disabled) like the real path: focus prev
    # and navigate back/forward is not required; record current focus after transition.
    observe(
        "pager_last_page",
        json.dumps(
            {
                "pageIndex": (last_page_state or {}).get("tablePageIndex"),
                "rangeText": (last_page_state or {}).get("rangeText"),
                "active": focus(),
                "nextDisabled": page.evaluate(
                    "(() => { const b = document.querySelector('#view-root [data-role=\"task-table-page-next\"]'); return b ? { disabled: b.disabled, ariaDisabled: b.getAttribute('aria-disabled') } : null; })()"
                ),
            },
            sort_keys=True,
        )[:900],
    )

    # 6. Shell polite live region refresh announcement on the workflow view.
    before_live = page.evaluate("String((document.getElementById('shell-live-region') || {}).textContent || '')")
    alt_revision = page.evaluate(
        "(() => { const app = globalThis.__dashboardShellApp; const rev = app.getState().revision; return rev && rev.endsWith('a'.repeat(64)) ? 'sha256:' + 'b'.repeat(64) : 'sha256:' + 'a'.repeat(64); })()"
    )
    refresh_js = (
        "(async () => { const app = globalThis.__dashboardShellApp; "
        "const r = await app.handleStateChanged({ project_id: "
        + json.dumps(project_id)
        + ", revision: "
        + json.dumps(str(alt_revision))
        + ", changed_domains: ['workflow'] }); return r; })()"
    )
    refresh_result = page.evaluate(refresh_js, await_promise=True, timeout=30.0)
    announced = ""
    deadline = time.time() + 8.0
    while time.time() < deadline:
        announced = str(page.evaluate("String((document.getElementById('shell-live-region') || {}).textContent || '')") or "")
        if "Dashboard" in announced and "updated" in announced and announced != before_live:
            break
        time.sleep(0.1)
    live_after = page.evaluate(_KEYBOARD_DOM_JS)
    add(
        "aria_live_polite_refresh_announcement",
        bool(
            isinstance(refresh_result, dict)
            and refresh_result.get("applied")
            and "Dashboard" in announced
            and "updated" in announced
            and (live_after or {}).get("dropped") in (0, None)
        ),
        f"applied={(refresh_result or {}).get('applied') if isinstance(refresh_result, dict) else refresh_result} before={before_live[:80]!r} after={announced[:120]!r} dropped={(live_after or {}).get('dropped')}",
    )
    # 7. DAG label bounding boxes again at compact/overview zoom after keyboard changes.
    page.evaluate(
        "(() => { const node = document.querySelector('#view-root [data-role=\"dag-node\"]'); if (node) { node.focus(); } return true; })()"
    )
    for _ in range(3):
        page.press_key("-", "Minus", 189)
        time.sleep(0.1)
    bbox_js = r"""
    (() => {
      const view = document.querySelector("#view-root [data-role='workflow-view']");
      if (!view) return null;
      const nodes = Array.from(view.querySelectorAll("[data-role='dag-node']"));
      const labels = new Map(Array.from(view.querySelectorAll("[data-role='dag-node-label']")).map((el) => [el.getAttribute("data-task-id"), el]));
      let checked = 0;
      let maxOverflow = 0;
      let worst = "";
      const bad = [];
      for (const node of nodes) {
        const taskId = node.getAttribute("data-task-id");
        const label = labels.get(taskId);
        if (!label) continue;
        const rectX = Number(node.getAttribute("x"));
        const rectW = Number(node.getAttribute("width"));
        const labelX = Number(label.getAttribute("x"));
        const box = label.getBBox();
        checked += 1;
        const overflow = Math.max(labelX + box.width - (rectX + rectW), rectX - labelX);
        if (overflow > maxOverflow) { maxOverflow = overflow; worst = taskId; }
        if (overflow > 0.75) bad.push(`${taskId}:${overflow.toFixed(1)}`);
      }
      const svg = view.querySelector("[data-role='workflow-graph-svg']");
      return { checked, maxOverflow: Number(maxOverflow.toFixed(2)), worst, bad: bad.slice(0, 5), semantic: svg ? svg.getAttribute("data-semantic-zoom") : null, zoom: svg ? svg.getAttribute("data-zoom") : null };
    })()
    """
    compact_bbox = page.evaluate(bbox_js)
    observe("dag_label_bbox_compact_overview", json.dumps(compact_bbox, sort_keys=True))

    # 8. Documents view without a mouse: Tab to the Documents tab, Enter, Tab to a
    # document selection button, Enter, then verify the reader heading hierarchy
    # and derived limitation.
    reset_focus()
    docs_tab_tabs = tab_until(
        "documents tab",
        "Boolean(document.activeElement && document.activeElement.matches && document.activeElement.matches('#project-tabs a[data-view=\"documents\"]'))",
        max_tabs=40,
    )
    page.press_key("Enter", "Enter", 13)
    docs_mounted = _wait_for(
        page,
        "Boolean(document.querySelector('#view-root [data-role=\"documents-view\"]') && document.querySelector('#view-root [data-role=\"select-document\"]'))",
        timeout=20.0,
    )
    time.sleep(0.2)
    reset_focus()
    doc_tabs = tab_until(
        "document select",
        "Boolean(document.activeElement && document.activeElement.getAttribute('data-role') === 'select-document')",
        max_tabs=60,
    )
    page.press_key("Enter", "Enter", 13, text="\r")
    doc_ready = _wait_for(
        page,
        "Boolean(document.querySelector('#view-root [data-role=\"document-content\"]'))",
        timeout=15.0,
    )
    time.sleep(0.15)
    reader = page.evaluate(
        "(() => { const reader = document.querySelector('#view-root [data-role=\"document-reader\"]'); const content = document.querySelector('#view-root [data-role=\"document-content\"]'); const headings = reader ? Array.from(reader.querySelectorAll('h1,h2,h3,h4,h5,h6')).filter((h) => !h.closest('[hidden]')).map((h) => Number(h.tagName.slice(1))) : []; const text = reader ? String(reader.textContent || '') : ''; return { hasReader: Boolean(reader), hasContent: Boolean(content), headings, derived: /canonical state\\.json and structured endpoints remain authoritative/.test(text), revision: /Project revision:/.test(text), label: (() => { const l = reader ? reader.querySelector('[data-role=\"document-content-label\"]') : null; return l ? l.tagName.toLowerCase() + ':' + String(l.textContent || '').trim() : null; })() }; })()"
    )
    doc_headings = reader.get("headings") or []
    doc_problems = []
    if not reader.get("hasReader") or not reader.get("hasContent"):
        doc_problems.append("missing reader/content")
    if not doc_headings or doc_headings[0] != 4:
        doc_problems.append(f"first heading {doc_headings[:1]}")
    if any(level < 4 or level > 6 for level in doc_headings):
        doc_problems.append("heading outside h4-h6")
    for previous, current in zip(doc_headings, doc_headings[1:]):
        if current > previous + 1:
            doc_problems.append(f"heading depth skip h{previous}->h{current}")
    if not reader.get("derived") or not reader.get("revision"):
        doc_problems.append("missing derived/revision labels")
    add(
        "documents_keyboard_tab_enter_reader_heading_hierarchy_derived",
        docs_tab_tabs is not None
        and docs_mounted is not None
        and doc_tabs is not None
        and doc_ready is not None
        and not doc_problems,
        f"tabTabs={docs_tab_tabs} mounted={bool(docs_mounted)} selectTabs={doc_tabs} ready={bool(doc_ready)} headings={doc_headings} label={reader.get('label')} problems={doc_problems}",
    )
    return keyboard


def _run_a11y_harness_browser_checks() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Serve a11y_harness.html via the restricted allowlist server and run it in Chromium."""
    from dashboard.tests.frontend.run_browser_harness import HarnessConfig, HarnessServer

    results: list[dict[str, Any]] = []
    metadata: dict[str, Any] = {}
    chromium = shutil.which("chromium")
    if not chromium:
        return results, metadata
    with tempfile.TemporaryDirectory(prefix="dashboard-a11y-harness-") as tmp:
        tmp_path = Path(tmp)
        server = HarnessServer(
            HarnessConfig(host="127.0.0.1", port=0),
            log_callback=lambda _line: None,
        )
        server.start_background()
        try:
            url = server.base_url + "/frontend/a11y_harness.html#/projects/mem/overview"
            with _ChromiumPage(tmp_path, "a11y-harness") as page:
                page.set_viewport(1280, 900, 1.0)
                page.navigate(url)
                summary: dict[str, Any] = {}
                deadline = time.time() + 90.0
                while time.time() < deadline:
                    summary = page.evaluate(_HARNESS_WAIT_JS) or {}
                    if summary.get("state") in ("pass", "fail"):
                        break
                    time.sleep(0.2)
                metadata["summary"] = summary
                failure_texts = page.evaluate(
                    "Array.from(document.querySelectorAll('#harness-results .case-fail')).map((el) => String(el.textContent || '').trim()).slice(0, 5)"
                )
                metadata["failures"] = failure_texts
                results.append(
                    {
                        "name": "browser.harness.testkit_suite_pass_counts",
                        "ok": summary.get("state") == "pass"
                        and int(summary.get("failed", 1)) == 0
                        and int(summary.get("total", 0)) >= 168
                        and int(summary.get("passed", 0)) == int(summary.get("total", -1)),
                        "detail": json.dumps(
                            {"summary": summary, "failures": failure_texts}, sort_keys=True
                        ),
                    }
                )
                dom_result = page.evaluate(_HARNESS_DOM_JS) or {}
                for item in dom_result.get("results", []):
                    results.append(
                        {
                            "name": f"browser.harness.{item.get('name')}",
                            "ok": bool(item.get("ok")),
                            "detail": item.get("detail", ""),
                        }
                    )
                # Keyboard demo: first Tab skip link -> Enter main.
                page.evaluate(
                    "(() => { const a = document.activeElement; if (a && typeof a.blur === 'function') a.blur(); document.body.setAttribute('tabindex', '-1'); document.body.focus({ preventScroll: true }); window.scrollTo(0, 0); return true; })()"
                )
                time.sleep(0.05)
                page.press_key("Tab", "Tab", 9)
                first = page.evaluate(_KEYBOARD_STATE_JS)
                page.press_key("Enter", "Enter", 13)
                time.sleep(0.08)
                after_enter = page.evaluate(_KEYBOARD_STATE_JS)
                results.append(
                    {
                        "name": "browser.harness.keyboard_skip_link_first_tab_enter_main",
                        "ok": bool(
                            first
                            and first.get("tag") == "a"
                            and "skip-link" in str(first.get("cls", ""))
                            and after_enter
                            and after_enter.get("id") == "main-content"
                        ),
                        "detail": f"first={json.dumps(first, sort_keys=True)} after={json.dumps(after_enter, sort_keys=True)}",
                    }
                )
                # 320px reflow check on the harness page after the case list loaded.
                page.set_viewport(320, 800, 1.0)
                time.sleep(0.2)
                reflow_320 = page.evaluate(_HARNESS_DOM_JS) or {}
                for item in reflow_320.get("results", []):
                    if item.get("name") in ("harness.reflow_no_horizontal_scroll", "harness.target_sizes"):
                        results.append(
                            {
                                "name": f"browser.harness.reflow320.{item.get('name')}",
                                "ok": bool(item.get("ok")),
                                "detail": item.get("detail", ""),
                            }
                        )
                page.set_viewport(640, 450, 2.0)
                time.sleep(0.2)
                reflow_zoom = page.evaluate(
                    "(() => { const d = document.documentElement; const b = document.body; return { innerWidth: window.innerWidth, dpr: window.devicePixelRatio, docClient: d.clientWidth, docScroll: d.scrollWidth, bodyScroll: b.scrollWidth }; })()"
                )
                results.append(
                    {
                        "name": "browser.harness.zoom200_no_horizontal_scroll",
                        "ok": int(reflow_zoom.get("innerWidth", -1)) == 640
                        and abs(float(reflow_zoom.get("dpr", 0)) - 2.0) < 0.01
                        and int(reflow_zoom.get("docScroll", 9999)) - int(reflow_zoom.get("docClient", 0)) <= 1
                        and int(reflow_zoom.get("bodyScroll", 9999)) - int(reflow_zoom.get("docClient", 0)) <= 1,
                        "detail": json.dumps(reflow_zoom, sort_keys=True),
                    }
                )
        finally:
            server.stop()
    return results, metadata


class RealBrowserPhase3AccessibilityTests(unittest.TestCase):
    """Real served-shell + harness checks in preinstalled Chromium headless (CDP)."""

    maxDiff = None
    served_results: list[dict[str, Any]] | None = None
    served_metadata: dict[str, Any] | None = None
    harness_results: list[dict[str, Any]] | None = None
    harness_metadata: dict[str, Any] | None = None
    skip_reason: str | None = None

    @classmethod
    def setUpClass(cls) -> None:
        if not shutil.which("chromium"):
            cls.skip_reason = (
                "No preinstalled Chromium detected; served-shell real-browser checks are skipped "
                "and recorded as a documented tooling limitation (Q-002)."
            )
            return
        try:
            cls.served_results, cls.served_metadata = _run_served_shell_browser_checks()
        except Exception as exc:  # noqa: BLE001
            cls.served_results = [
                {
                    "name": "browser.served_shell_setup",
                    "ok": False,
                    "detail": f"{type(exc).__name__}: {exc}",
                }
            ]
            cls.served_metadata = {}
        try:
            cls.harness_results, cls.harness_metadata = _run_a11y_harness_browser_checks()
        except Exception as exc:  # noqa: BLE001
            cls.harness_results = [
                {
                    "name": "browser.a11y_harness_setup",
                    "ok": False,
                    "detail": f"{type(exc).__name__}: {exc}",
                }
            ]
            cls.harness_metadata = {}

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.skip_reason:
            print(cls.skip_reason)
            return
        served = cls.served_results or []
        harness = cls.harness_results or []
        passed = sum(1 for item in served + harness if item.get("ok"))
        failed = sum(1 for item in served + harness if not item.get("ok"))
        print(
            f"Phase 3 real-browser accessibility checks: {'PASS' if failed == 0 else 'FAIL'} "
            f"({passed} passed, {failed} failed, {len(served) + len(harness)} total; "
            f"served={len(served)} harness={len(harness)})"
        )
        for mode in (cls.served_metadata or {}).get("modes", []):
            print(f"  [MODE] {mode['name']}: viewport={json.dumps(mode.get('viewport'), sort_keys=True)} metrics={json.dumps(mode.get('metrics'), sort_keys=True)}")
        for entry in (cls.served_metadata or {}).get("keyboard", []):
            if ".observe." in entry.get("name", ""):
                print(f"  [OBSERVE] {entry['name']}: {entry['detail']}")
        payload = (cls.served_metadata or {}).get("payload")
        if payload is not None:
            print(f"  [PAYLOAD] {json.dumps(payload, sort_keys=True)}")
        events_log = (cls.served_metadata or {}).get("server_events_log")
        if events_log:
            print(f"  [SSE_LOG] {json.dumps(events_log)}")
        summary = (cls.harness_metadata or {}).get("summary")
        if summary is not None:
            print(f"  [HARNESS] {json.dumps(summary, sort_keys=True)} failures={json.dumps((cls.harness_metadata or {}).get('failures', []))}")

    def setUp(self) -> None:
        if self.skip_reason:
            self.skipTest(self.skip_reason)

    def _assert_selected(self, results: list[dict[str, Any]] | None, fragments: tuple[str, ...]) -> None:
        assert results is not None
        selected = [item for item in results if any(fragment in item["name"] for fragment in fragments)]
        failures = [item for item in selected if not item["ok"]]
        if failures:
            self.fail(
                "\n".join(f"FAIL {item['name']}: {item['detail']}" for item in failures)
            )
        if not selected:
            self.fail(f"no browser checks matched {fragments}")

    def test_01_served_workflow_structure_reflow_targets_contrast_limits(self) -> None:
        self._assert_selected(
            self.served_results,
            (
                ".viewport",
                ".shell.landmarks_and_skip",
                ".workflow.view_labelled",
                ".workflow.heading_outline",
                ".workflow.regions_labelled",
                ".workflow.labels_and_controls",
                ".workflow.table_alternative",
                ".workflow.pager_semantics",
                ".workflow.skip_target_focusable",
                ".workflow.dom_caps",
                ".workflow.reflow_no_horizontal_scroll",
                ".workflow.target_sizes_html",
                ".workflow.focus_visible",
                ".workflow.contrast_text_aa",
                ".workflow.contrast_focus_non_text",
                ".workflow.freshness_noncolor_limitations",
                ".workflow.dag_label_bbox_fit",
                ".workflow.resources_same_origin",
                ".workflow.aria_live_regions",
                ".workflow.connection_status_truthful",
            ),
        )
        # All three viewport modes ran.
        modes = {entry["name"] for entry in (self.served_metadata or {}).get("modes", [])}
        self.assertEqual(modes, {"desktop1280", "zoom200_640", "reflow320"})

    def test_02_served_keyboard_skip_shortcuts_drawer_pager(self) -> None:
        self._assert_selected(
            self.served_results,
            (
                ".keyboard.first_tab_skip_link",
                ".keyboard.skip_link_enter_focuses_main_preserves_route",
                ".keyboard.skip_graph_table_target_focus",
                ".keyboard.skip_table_next_tab_enters_first_row",
                ".keyboard.skip_table_route_preserved",
                ".keyboard.filters_keyboard_tab_search_coalesced_query_filters_graph_table",
                ".keyboard.filters_keyboard_clear_all_restores_filters_focus_search",
                ".keyboard.collapse_expand_keyboard_enter_updates_aria_and_restores_nodes",
                ".keyboard.graph_region_arrow_pan_keeps_focus_region",
                ".keyboard.node_focus_equals_zooms_in_and_keeps_focus_node",
                ".keyboard.node_focus_0_resets_zoom_keeps_selection_closed",
                ".keyboard.node_focus_minus_zooms_out_restores_node_focus_after_semantic_rebuild",
                ".keyboard.node_focus_R_resets_zoom_keeps_node_focus",
                ".keyboard.node_focus_F_fits_within_bounds",
                ".keyboard.node_focus_arrow_moves_node_not_viewport_zoom",
                ".keyboard.drawer_enter_opens_modal_focus_close_and_inert_background",
                ".keyboard.drawer_escape_closes_restores_inert_and_returns_focus_to_origin",
                ".keyboard.pager_next_keyboard_page2_bounded_and_range_updated",
                ".keyboard.aria_live_polite_refresh_announcement",
                ".keyboard.documents_keyboard_tab_enter_reader_heading_hierarchy_derived",
            ),
        )
        # Observation records must exist for W6 Low areas (recorded in evidence.md).
        names = {entry["name"] for entry in (self.served_results or [])}
        self.assertIn("browser.desktop1280.observe.pager_focus_and_aria_rowindex", names)
        self.assertIn("browser.desktop1280.observe.pager_last_page", names)
        self.assertIn("browser.desktop1280.observe.dag_label_bbox_compact_overview", names)

    def test_03_served_payload_inertness_real_dom(self) -> None:
        self._assert_selected(
            self.served_results,
            (".payload.inert_text_no_live_dom_no_dangerous_href_no_external",),
        )
        payload = (self.served_metadata or {}).get("payload") or {}
        self.assertFalse(payload.get("forbiddenTags"), payload)
        self.assertFalse(payload.get("badAttributes"), payload)
        self.assertFalse(payload.get("badUrls"), payload)
        self.assertFalse(payload.get("badAnchors"), payload)
        self.assertFalse(payload.get("missingInert"), payload)

    def test_04_a11y_harness_real_browser(self) -> None:
        self._assert_selected(
            self.harness_results,
            (
                "browser.harness.testkit_suite_pass_counts",
                "browser.harness.harness.landmarks",
                "browser.harness.harness.heading_outline",
                "browser.harness.harness.labelled_controls",
                "browser.harness.harness.table_alternative",
                "browser.harness.harness.graph_demo_dom",
                "browser.harness.harness.dialog_markup",
                "browser.harness.harness.malicious_payload_inert",
                "browser.harness.harness.resources_same_origin",
                "browser.harness.harness.target_sizes",
                "browser.harness.harness.reflow_no_horizontal_scroll",
                "browser.harness.harness.results_regions",
                "browser.harness.harness.live_region_polite_initial_suppressed",
                "browser.harness.keyboard_skip_link_first_tab_enter_main",
                "browser.harness.reflow320.harness.reflow_no_horizontal_scroll",
                "browser.harness.reflow320.harness.target_sizes",
                "browser.harness.zoom200_no_horizontal_scroll",
            ),
        )
        summary = (self.harness_metadata or {}).get("summary") or {}
        self.assertEqual(summary.get("state"), "pass", summary)
        self.assertEqual(int(summary.get("failed", 1)), 0, summary)


if __name__ == "__main__":
    unittest.main()
