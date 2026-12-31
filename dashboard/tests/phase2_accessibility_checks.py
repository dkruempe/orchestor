#!/usr/bin/env python3
"""Phase 2 accessibility static/served checks for T-022B.

This module is the executable accessibility evidence harness for the Phase 2
dashboard shell and views.  It is stdlib-only, read-only with respect to the
repository and writes only inside temporary directories for the optional
preinstalled-headless-Chromium served-shell checks.

What it verifies
----------------
* Static shell/view/CSS assertions: no inline script/style/handlers, no
  external URLs/resources, semantic landmarks/headings/skip link, labelled
  controls and landmarks, project switcher/project nav aria-current,
  aria-live polite coalescing attributes/initial suppression, focus-visible,
  reduced-motion and >=24px target sizes, non-color cues, shared status legend,
  freshness state+reason+last-evidence/icon/aria surfaces, contextual
  ACTIVE-not-liveness / VERIFIED / derived-gate limitation labels, document
  heading hierarchy and the no-mutation-control boundary.
* The Phase 2 frontend Node wrapper suite (`node --test`) when Node >= 20 is
  available (with an explicit skipped/limitation record when it is absent).
* Preflight Q-001/Q-002 environment facts and the restricted browser harness
  availability (read-only; no installs/network).
* Served-shell real-browser checks through the preinstalled Chromium headless
  browser and Chrome DevTools Protocol (CDP) over a loopback debugging socket:
  the real shell and API server run against a temporary healthy fixture and a
  temporary copy of the static assets with a same-origin harness module added
  to the copied index.html (the repository static files are never edited).
  Viewports cover desktop 1280x900, 200%-zoom-equivalent 640x450 @ DPR 2, and
  320px reflow; checks cover skip-link routing, connection banner states,
  document heading hierarchy, landmarks/headings, focus-visible, target sizes,
  aria-live shell announcements, contrast and no-horizontal-scroll reflow
  across the shell/overview/project/health/model-lock/agents/delegations/
  activity/documents screens.  When Chromium is absent these checks are
  recorded as a documented tooling limitation instead of a false claim.

Run via the restricted-shell-safe module invocation::

    python3 -m unittest dashboard.tests.phase2_accessibility_checks -v

The class-level tearDown prints a clear ``PASS``/``FAIL`` summary.  A direct
standalone invocation is also supported when ``python3 -m
dashboard.tests.phase2_accessibility_checks`` is permitted: it prints the
summary and exits nonzero on any failed check or GAP.  Fail-closed semantics:
a recorded GAP is never treated as a pass.
"""
from __future__ import annotations

import atexit
import base64
import hashlib
import html
import http.client
import importlib.util
import io
import json
import os
import platform
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from pathlib import Path
from typing import Any

# Restricted-shell note: the canonical prefixed form
# `PYTHONDONTWRITEBYTECODE=1 python3 -B` is rejected by the shell allowlist used
# for this task.  Stop this process writing bytecode for subsequent imports and
# remove only generated cache files at exit (mirrors test_http_server.py).
sys.dont_write_bytecode = True

REPO_ROOT = Path(__file__).resolve().parents[2]
STATIC_ROOT = REPO_ROOT / "dashboard" / "static"
CSS_DIR = STATIC_ROOT / "css"
JS_DIR = STATIC_ROOT / "js"
VIEWS_DIR = JS_DIR / "views"
CASES_DIR = REPO_ROOT / "dashboard" / "tests" / "frontend" / "cases"
NODE_TESTS_DIR = REPO_ROOT / "dashboard" / "tests" / "frontend" / "node"
EVIDENCE_REL = "dashboard/evidence/phase2-accessibility.md"
PROJECT_ID = "fixture-project"

CORE_JS_FILES = (
    "api.mjs",
    "app.mjs",
    "dom.mjs",
    "format.mjs",
    "markdown.mjs",
    "router.mjs",
    "routes.mjs",
    "sse-client.mjs",
    "state.mjs",
    "styles.mjs",
)
PHASE2_VIEW_FILES = (
    "projects.mjs",
    "project.mjs",
    "health.mjs",
    "model-lock.mjs",
    "agents.mjs",
    "delegations.mjs",
    "activity.mjs",
    "documents.mjs",
)
CSS_FILES = (
    "base.css",
    "layout.css",
    "components.css",
    "views-a.css",
    "views-b.css",
    "views-c.css",
)
NODE_WRAPPER_FILES = (
    "client-core.test.mjs",
    "markdown.test.mjs",
    "shell.test.mjs",
    "sse-client.test.mjs",
    "views-a.test.mjs",
    "views-b.test.mjs",
    "views-c.test.mjs",
    "views-d.test.mjs",
)
CASE_FILES = (
    "client-core.cases.mjs",
    "markdown.cases.mjs",
    "shell.cases.mjs",
    "sse-client.cases.mjs",
    "views-a.cases.mjs",
    "views-b.cases.mjs",
    "views-c.cases.mjs",
    "views-d.cases.mjs",
)

EXPECTED_FRESHNESS_STATES = (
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
EXPECTED_LEGEND_KEYS = {
    ("freshness", state) for state in EXPECTED_FRESHNESS_STATES
} | {
    ("task", key)
    for key in ("PENDING", "IN_PROGRESS", "COMPLETED", "FAILED", "BLOCKED", "ACCEPTED")
} | {
    ("gate", key) for key in ("PASS", "FAIL", "PENDING", "MISSING")
} | {
    ("context", key) for key in ("derived", "lightweight", "degraded", "verified")
} | {
    ("connection", key)
    for key in ("idle", "connected", "polling", "reconnecting", "disconnected")
}
CONTRAST_TONES = (
    "active",
    "waiting",
    "idle",
    "completed",
    "failed",
    "blocked",
    "reviewing",
    "stale",
    "unknown",
    "pending",
    "pass",
    "fail",
    "missing",
    "derived",
    "lightweight",
    "degraded",
    "verified",
    "connected",
    "reconnecting",
    "disconnected",
)

# --------------------------------------------------------------------------- bytecode cleanup


def _process_start_ns() -> int:
    try:
        proc_stat = Path("/proc/self/stat").read_text(encoding="ascii")
        fields_after_comm = proc_stat.rsplit(")", 1)[1].split()
        start_ticks = int(fields_after_comm[19])
        clk_tck = os.sysconf("SC_CLK_TCK")
        btime = None
        for line in Path("/proc/stat").read_text(encoding="ascii").splitlines():
            if line.startswith("btime "):
                btime = int(line.split()[1])
                break
        if btime is not None and clk_tck > 0:
            return int((btime + start_ticks / clk_tck) * 1_000_000_000)
    except (OSError, ValueError, IndexError):
        pass
    try:
        return os.stat("/proc/self").st_ctime_ns
    except OSError:
        return 0


_PROCESS_START_NS = _process_start_ns()
_DASHBOARD_DIR = REPO_ROOT / "dashboard"


def _remove_generated_bytecode_for(
    modules: Any,
    *,
    dashboard_dir: Path,
    process_start_ns: int,
) -> None:
    """Remove only bytecode caches for loaded dashboard modules this process made.

    Never walks the repository or recursively deletes directories: derives the
    exact ``__pycache__/*.pyc`` path for each already-loaded module under
    ``dashboard_dir`` whose cache file was created at or after
    ``process_start_ns``, unlinks only that regular file (never a symlink) and
    removes the parent ``__pycache__`` directory only when ``os.rmdir``
    confirms it is empty.  Pre-existing/unowned bytecode is left untouched.
    """
    cache_dirs: set[Path] = set()
    for module in list(modules):
        module_file = getattr(module, "__file__", None)
        if not isinstance(module_file, str) or not module_file:
            continue
        source = Path(module_file)
        try:
            resolved = source.resolve()
        except OSError:
            continue
        if not resolved.is_relative_to(dashboard_dir):
            continue
        if resolved.suffix == ".pyc":
            candidates = [resolved]
        elif resolved.suffix == ".py":
            try:
                candidates = [Path(importlib.util.cache_from_source(str(resolved)))]
            except (NotImplementedError, ValueError):
                continue
        else:
            continue
        for candidate in candidates:
            try:
                if candidate.is_symlink() or not candidate.is_file():
                    continue
                if candidate.stat().st_mtime_ns < process_start_ns:
                    continue
                candidate.unlink()
            except OSError:
                continue
            cache_dirs.add(candidate.parent)
    for cache_dir in sorted(cache_dirs, key=lambda path: len(path.parts), reverse=True):
        try:
            if (
                cache_dir.name != "__pycache__"
                or cache_dir.is_symlink()
                or not cache_dir.is_dir()
            ):
                continue
            os.rmdir(cache_dir)
        except OSError:
            pass


def _remove_generated_bytecode() -> None:
    """Remove only bytecode caches for dashboard modules loaded by this process."""
    _remove_generated_bytecode_for(
        sys.modules.values(),
        dashboard_dir=_DASHBOARD_DIR,
        process_start_ns=_PROCESS_START_NS,
    )


atexit.register(_remove_generated_bytecode)

# --------------------------------------------------------------------------- check collector


class CheckCollector:
    """Collects named PASS/FAIL/SKIP checks with a concise summary."""

    def __init__(self) -> None:
        self.results: list[dict[str, Any]] = []

    def check(self, name: str, condition: Any, detail: str = "") -> bool:
        ok = bool(condition)
        self.results.append(
            {
                "name": name,
                "status": "PASS" if ok else "FAIL",
                "detail": str(detail),
            }
        )
        return ok

    def skip(self, name: str, detail: str = "") -> None:
        self.results.append({"name": name, "status": "SKIP", "detail": str(detail)})

    def gap(self, name: str, detail: str = "") -> None:
        """Record a verified deficiency outside this task's owned paths."""
        self.results.append({"name": name, "status": "GAP", "detail": str(detail)})

    def extend(self, other: "CheckCollector") -> None:
        self.results.extend(other.results)

    @property
    def failures(self) -> list[dict[str, Any]]:
        return [result for result in self.results if result["status"] == "FAIL"]

    @property
    def gaps(self) -> list[dict[str, Any]]:
        return [result for result in self.results if result["status"] == "GAP"]

    @property
    def passed(self) -> int:
        return sum(1 for result in self.results if result["status"] == "PASS")

    @property
    def skipped(self) -> int:
        return sum(1 for result in self.results if result["status"] == "SKIP")

    @property
    def failed(self) -> int:
        return len(self.failures)

    @property
    def ok(self) -> bool:
        # Fail closed: any FAIL or GAP means the accessibility gate is not met.
        return self.failed == 0 and len(self.gaps) == 0

    def summary_lines(self, *, verbose: bool = False) -> list[str]:
        lines: list[str] = []
        if verbose:
            for result in self.results:
                detail = f" — {result['detail']}" if result["detail"] else ""
                lines.append(f"[{result['status']}] {result['name']}{detail}")
        label = "PASS" if self.ok else "FAIL"
        lines.append(
            f"Phase 2 accessibility checks: {label} "
            f"({self.passed} passed, {self.failed} failed, {len(self.gaps)} gaps, "
            f"{self.skipped} skipped, {len(self.results)} total)"
        )
        for result in self.failures:
            lines.append(f"  FAIL {result['name']}: {result['detail']}")
        for result in self.gaps:
            lines.append(f"  GAP {result['name']}: {result['detail']}")
        return lines


# --------------------------------------------------------------------------- helpers


def _read(rel: str | Path) -> str:
    path = Path(rel)
    if not path.is_absolute():
        path = REPO_ROOT / path
    return path.read_text(encoding="utf-8")


def _paths() -> dict[str, Path]:
    return {
        "index": STATIC_ROOT / "index.html",
        "css": [CSS_DIR / name for name in CSS_FILES],
        "core_js": [JS_DIR / name for name in CORE_JS_FILES],
        "views": [VIEWS_DIR / name for name in PHASE2_VIEW_FILES],
        "cases": [CASES_DIR / name for name in CASE_FILES],
        "node": [NODE_TESTS_DIR / name for name in NODE_WRAPPER_FILES],
    }


def _strip_css_comments(css: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def _css_rules(css: str) -> list[tuple[str, str]]:
    text = _strip_css_comments(css)
    rules: list[tuple[str, str]] = []
    for match in re.finditer(r"([^{}]+)\{([^{}]*)\}", text):
        selector = match.group(1).strip()
        body = match.group(2)
        if selector.startswith("@"):
            continue
        rules.append((selector, body))
    return rules


def _find_rule(css: str, selector_substring: str, body_pattern: str | None = None) -> bool:
    for selector, body in _css_rules(css):
        if selector_substring in selector:
            if body_pattern is None or re.search(body_pattern, body):
                return True
    return False


def _hex_to_rgb(value: str) -> tuple[float, float, float]:
    raw = value.strip().lstrip("#")
    if len(raw) == 3:
        raw = "".join(ch * 2 for ch in raw)
    if len(raw) != 6 or not re.fullmatch(r"[0-9a-fA-F]{6}", raw):
        raise ValueError(f"invalid hex color: {value!r}")
    return tuple(float(int(raw[index : index + 2], 16)) for index in (0, 2, 4))  # type: ignore[return-value]


def _relative_luminance(rgb: tuple[float, float, float]) -> float:
    channels = []
    for value in rgb:
        srgb = value / 255.0
        channels.append(
            srgb / 12.92 if srgb <= 0.04045 else ((srgb + 0.055) / 1.055) ** 2.4
        )
    r, g, b = channels
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast_ratio(foreground: str, background: str) -> float:
    lum_fg = _relative_luminance(_hex_to_rgb(foreground))
    lum_bg = _relative_luminance(_hex_to_rgb(background))
    lighter, darker = max(lum_fg, lum_bg), min(lum_fg, lum_bg)
    return (lighter + 0.05) / (darker + 0.05)


def _parse_base_tokens(css: str) -> dict[str, str]:
    tokens: dict[str, str] = {}
    for match in re.finditer(r"--([a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", css):
        tokens[match.group(1)] = match.group(2).lower()
    return tokens


_PREFLIGHT_CACHE: dict[str, Any] | None = None


def _child_process_env(*, home: str | None = None) -> dict[str, str]:
    """Minimal allowlisted environment for Node/Chromium child processes.

    Drops OpenCode/orchestration and other sensitive variables; retains only
    binary lookup, locale, timezone and temporary-directory configuration.
    """
    allowed = {
        "PATH",
        "LANG",
        "LANGUAGE",
        "LC_ALL",
        "LC_CTYPE",
        "LC_MESSAGES",
        "TZ",
        "TMPDIR",
        "TMP",
        "TEMP",
        "XDG_RUNTIME_DIR",
    }
    env = {key: value for key, value in os.environ.items() if key in allowed}
    env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
    env["HOME"] = home if home is not None else tempfile.gettempdir()
    return env


def _preflight_report() -> dict[str, Any]:
    global _PREFLIGHT_CACHE
    if _PREFLIGHT_CACHE is None:
        from dashboard.tests import preflight  # local import after dont_write_bytecode

        _PREFLIGHT_CACHE = preflight.collect_preflight()
    return _PREFLIGHT_CACHE


# --------------------------------------------------------------------------- static checks


def _check_files(c: CheckCollector) -> None:
    paths = _paths()
    required = [
        paths["index"],
        *paths["css"],
        *paths["core_js"],
        *paths["views"],
        *paths["cases"],
        *paths["node"],
        STATIC_ROOT / "js" / "views",
        REPO_ROOT / "dashboard" / "tests" / "preflight.py",
        REPO_ROOT / "dashboard" / "tests" / "frontend" / "run_browser_harness.py",
        REPO_ROOT / "dashboard" / "tests" / "frontend" / "testkit.mjs",
        REPO_ROOT / "dashboard" / "tests" / "frontend" / "browser_harness.html",
    ]
    missing = [str(path.relative_to(REPO_ROOT)) for path in required if not path.exists()]
    c.check("files.phase2_assets_present", not missing, ", ".join(missing))


def _check_shell_html(c: CheckCollector) -> None:
    html_text = _read("dashboard/static/index.html")
    lower = html_text.lower()
    requirements = {
        "doctype": "<!doctype html>" in lower,
        "lang_en": '<html lang="en">' in html_text,
        "viewport": 'name="viewport"' in html_text,
        "same_origin_css": all(
            f'href="/static/css/{name}"' in html_text for name in ("base.css", "layout.css", "components.css")
        ),
        "module_script_only": 'src="/static/js/app.mjs"' in html_text and 'type="module"' in html_text,
        "landmark_header": "<header" in lower and 'role="banner"' in html_text,
        "landmark_main": 'id="main-content"' in html_text and "<main" in lower and 'tabindex="-1"' in html_text,
        "landmark_nav_project": 'id="project-switcher"' in html_text and 'aria-label="Project switcher"' in html_text,
        "landmark_nav_breadcrumb": 'id="breadcrumb"' in html_text and 'aria-label="Breadcrumb"' in html_text,
        "landmark_nav_project_views": 'id="project-tabs"' in html_text and 'aria-label="Project views"' in html_text,
        "landmark_aside": "<aside" in lower,
        "landmark_footer": "<footer" in lower,
        "heading_h1": re.search(r"<h1\b", html_text) is not None,
        "heading_h2": re.search(r"<h2\b", html_text) is not None,
        "skip_link": 'class="skip-link"' in html_text and 'href="#main-content"' in html_text,
        "skip_link_first": html_text.find("skip-link") < html_text.find('id="app-shell"'),
        "read_only_badge": 'data-badge="read-only"' in html_text and "Read-only" in html_text,
        "localhost_badge": 'data-badge="localhost-only"' in html_text and "Localhost only" in html_text,
        "shell_live_region": all(
            token in html_text
            for token in (
                'id="shell-live-region"',
                'class="visually-hidden"',
                'role="status"',
                'aria-live="polite"',
                'aria-atomic="true"',
            )
        ),
        "initial_idle_hidden_banner": 'data-connection="idle"' in html_text
        and 'id="connection-banner"' in html_text
        and "hidden" in html_text,
        "noscript": "<noscript>" in lower,
        "no_form_controls": re.search(r"<(?:form|button|input|select|textarea)\b", html_text, re.I) is None,
        "no_submit_actions": re.search(
            r"type\s*=\s*[\"']submit[\"']|formaction|method\s*=\s*[\"']post[\"']|\baction\s*=",
            html_text,
            re.I,
        )
        is None,
        "no_inline_style": re.search(r"<style\b", html_text, re.I) is None
        and re.search(r"\sstyle\s*=", html_text, re.I) is None,
        "no_inline_handlers": re.search(r"\son[a-z]+\s*=", html_text, re.I) is None,
        "no_external_urls": re.search(r"https?://", html_text, re.I) is None
        and re.search(r"(?:src|href)\s*=\s*[\"']//", html_text, re.I) is None,
    }
    failed = [name for name, ok in requirements.items() if not ok]
    c.check("shell.html_structure", not failed, ", ".join(failed))

    scripts = list(re.finditer(r"<script\b([^>]*)>([\s\S]*?)</script>", html_text, re.I))
    c.check(
        "shell.only_external_module_script",
        len(scripts) == 1
        and scripts[0].group(2).strip() == ""
        and 'type="module"' in scripts[0].group(1)
        and 'src="/static/js/app.mjs"' in scripts[0].group(1),
        f"scripts={len(scripts)}",
    )
    urls = re.findall(r"\b(?:href|src)\s*=\s*[\"']([^\"']*)[\"']", html_text, re.I)
    c.check(
        "shell.same_origin_assets",
        bool(urls) and all(url.startswith("#") or url.startswith("/static/") for url in urls),
        f"urls={urls}",
    )
    c.check(
        "shell.initial_labels_group",
        'aria-label="Dashboard mode"' in html_text
        and 'aria-labelledby="status-legend-heading"' in html_text
        and 'id="status-legend-heading"' in html_text,
        "shell groups and legend labelled",
    )


def _check_shell_legend(c: CheckCollector) -> None:
    html_text = _read("dashboard/static/index.html")
    app_js = _read("dashboard/static/js/app.mjs")
    pairs = {
        (group, key)
        for key, group in re.findall(
            r'data-legend-key="([^"]+)"\s+data-legend-group="([^"]+)"', html_text
        )
    }
    expected_pairs = {(group, key) for group, key in EXPECTED_LEGEND_KEYS}
    c.check(
        "legend.shared_all_pairs",
        expected_pairs.issubset(pairs),
        f"missing={sorted(expected_pairs - pairs)}",
    )
    groups = set(re.findall(r'data-legend-group="(freshness|task|gate|context|connection)"', html_text))
    c.check(
        "legend.groups_present",
        groups == {"freshness", "task", "gate", "context", "connection"},
        f"groups={sorted(groups)}",
    )
    item_blocks = re.findall(r'<li class="legend-item[^"]*"[^>]*>([\s\S]*?)</li>', html_text)
    c.check(
        "legend.items_text_icon_color",
        len(item_blocks) >= len(expected_pairs)
        and all(
            'aria-hidden="true"' in block
            and 'class="legend-label"' in block
            and 'class="legend-desc"' in block
            for block in item_blocks
        ),
        f"legend_items={len(item_blocks)}",
    )
    for phrase in (
        "Freshness states (evidence-age based, not live liveness)",
        "not provider-side attestation",
        "orchestration/orchctl.py",
        "not authoritative",
        "No lifecycle or mutation controls exist",
    ):
        c.check(f"legend.phrase.{abs(hash(phrase)) % 10000}", phrase in html_text.lower() if phrase == "not authoritative" else phrase in html_text, phrase)
    c.check(
        "legend.app_status_legend_present",
        "export const STATUS_LEGEND" in app_js
        and "export function renderStatusLegend" in app_js
        and "export function renderStatusBadge" in app_js
        and "formatCore.FRESHNESS_STATES.map" in app_js
        and "FRESHNESS_LEGEND" in app_js
        and "GATE_STATUS_META" in app_js
        and all(
            f'"{key}"' in app_js
            for group, key in expected_pairs
            if group != "freshness"
        ),
        "shared STATUS_LEGEND/renderStatusLegend/renderStatusBadge",
    )
    c.check(
        "legend.app_status_badge_icon_aria",
        all(
            token in app_js
            for token in ('role: "img"', '"aria-label": ariaLabel', "text: icon", "text: label")
        ),
        "status badge includes icon, text and aria-label",
    )


def _check_no_inline_or_external(c: CheckCollector) -> None:
    paths = _paths()
    bad: list[str] = []
    for path in [paths["index"], *paths["css"], *paths["core_js"], *paths["views"]]:
        rel = path.relative_to(REPO_ROOT).as_posix()
        text = _read(path)
        if re.search(r"https?://", text, re.I):
            bad.append(f"{rel}:external-url")
        if path.suffix == ".css":
            if re.search(r"@import\b|@font-face\b|url\s*\(", text, re.I):
                bad.append(f"{rel}:external-css-resource")
        elif path.suffix == ".html":
            if re.search(r"\son[a-z]+\s*=|<style\b|\sstyle\s*=", text, re.I):
                bad.append(f"{rel}:inline-style-or-handler")
            if re.search(r"<(?:form|button|input|select|textarea)\b", text, re.I):
                bad.append(f"{rel}:form-control")
        else:
            for sink in (
                "innerHTML",
                "outerHTML",
                "insertAdjacentHTML",
                "document.write",
                "eval(",
                "new Function",
                'setAttribute("style"',
                "setAttribute('style'",
            ):
                if sink in text:
                    bad.append(f"{rel}:sink:{sink}")
            if re.search(
                r"createElement\(\s*[\"'](?:script|style|iframe|object|embed|form|input|select|textarea)[\"']",
                text,
            ):
                bad.append(f"{rel}:unsafe-element-creation")
    c.check(
        "assets.no_inline_external_or_unsafe_sinks",
        not bad,
        "; ".join(bad[:12]),
    )
    dom_js = _read("dashboard/static/js/dom.mjs")
    c.check(
        "assets.dom_safety_guards",
        '"style"' in dom_js
        and '"script"' in dom_js
        and '"iframe"' in dom_js
        and 'lower.startsWith("on")' in dom_js
        and "BLOCKED_ATTRIBUTES" in dom_js
        and "isSafeUrlAttributeValue" in dom_js
        and "textContent" in dom_js,
        "dom.mjs blocks style/handlers/script tags/unsafe URLs and uses textContent",
    )
    # Test cases may contain deliberate inert external-link payloads; ensure
    # they never load external resources/scripts or unsafe markup at top level.
    case_bad: list[str] = []
    for path in paths["cases"]:
        rel = path.relative_to(REPO_ROOT).as_posix()
        text = _read(path)
        if re.search(r"<script[^>]+src\s*=\s*[\"']https?://", text, re.I):
            case_bad.append(f"{rel}:external-script")
        if re.search(r"fetch\(\s*[\"']https?://", text, re.I):
            case_bad.append(f"{rel}:external-fetch")
        if re.search(r"import\s*\(?\s*[\"']https?://", text, re.I):
            case_bad.append(f"{rel}:external-import")
    c.check("cases.no_external_resource_loading", not case_bad, "; ".join(case_bad))


def _check_css(c: CheckCollector) -> None:
    base = _read("dashboard/static/css/base.css")
    layout = _read("dashboard/static/css/layout.css")
    components = _read("dashboard/static/css/components.css")
    views_a = _read("dashboard/static/css/views-a.css")
    views_b = _read("dashboard/static/css/views-b.css")
    views_c = _read("dashboard/static/css/views-c.css")
    all_css = {"base": base, "layout": layout, "components": components, "views-a": views_a, "views-b": views_b, "views-c": views_c}
    c.check(
        "css.target_min_token",
        "--target-min: 24px" in base,
        "--target-min: 24px",
    )
    focus_files = {
        "base": base,
        "layout": layout,
        "views-a": views_a,
        "views-b": views_b,
        "views-c": views_c,
    }
    missing_focus = [
        name
        for name, css in focus_files.items()
        if not _find_rule(css, ":focus-visible", r"outline\s*:\s*3px\s+solid\s+var\(--color-focus\)")
    ]
    c.check(
        "css.focus_visible_outline",
        not missing_focus,
        ", ".join(missing_focus),
    )
    c.check(
        "css.base_focus_global",
        _find_rule(base, ":focus-visible", r"outline\s*:\s*3px\s+solid\s+var\(--color-focus\)")
        and "outline-offset" in base,
        "global :focus-visible outline",
    )
    motion_ok = all(
        "prefers-reduced-motion: reduce" in css
        and (
            "animation-duration: 0.01ms !important" in css
            or "animation: none !important" in css
            or "transition-duration: 0.01ms !important" in css
            or "transition: none !important" in css
        )
        for css in (base, views_a, views_b, views_c)
    )
    no_preference_ok = all(
        "prefers-reduced-motion: no-preference" in css for css in (base, views_a, views_b, views_c)
    )
    c.check("css.reduced_motion", motion_ok and no_preference_ok, "base + views-a/b/c reduced-motion rules")
    # Every CSS file that declares a transition/animation must guard it.
    unguarded = [
        name
        for name, css in all_css.items()
        if re.search(r"(?:transition|animation)\s*:", _strip_css_comments(css))
        and "prefers-reduced-motion: reduce" not in css
    ]
    c.check("css.transitions_guarded", not unguarded, ", ".join(unguarded))
    target_rules = [
        ("layout", layout, ".skip-link"),
        ("components", components, ".project-link"),
        ("components", components, ".breadcrumb-link"),
        ("components", components, ".tab-link"),
        ("components", components, ".recovery-link"),
        ("components", components, ".badge"),
        ("components", components, ".connection-status"),
        ("views-a", views_a, ".va-retry"),
        ("views-a", views_a, ".project-card-link"),
        ("views-a", views_a, ".view-link"),
        ("views-b", views_b, ".vb-action"),
        ("views-b", views_b, ".vb-inline-link"),
        ("views-b", views_b, ".view-link"),
        ("views-c", views_c, ".vc-control"),
        ("views-c", views_c, ".vc-ordinal-badge"),
        ("views-c", views_c, ".vc-document-plain summary"),
        ("views-c", views_c, ".view-link"),
    ]
    missing_target = []
    for label, css, selector in target_rules:
        hit = False
        for rule_selector, body in _css_rules(css):
            if selector in rule_selector and re.search(
                r"min-(?:height|width)\s*:\s*(?:var\(--target-min\)|[2-9]\d(?:\d+)?px)",
                body,
            ):
                hit = True
                break
        if not hit:
            missing_target.append(f"{label}:{selector}")
    c.check(
        "css.target_size_24px",
        not missing_target,
        ", ".join(missing_target),
    )
    reflow_ok = (
        "overflow-wrap: anywhere" in base
        and "min-width: 0" in base
        and "min-width: 0" in layout
        and all(f"@media (max-width: {width}px)" in layout for width in (1024, 768, 480, 320))
        and all("max-width: 100%" in css for css in (views_a, views_b, views_c))
        and all("min-width: 0" in css for css in (views_a, views_b, views_c))
        and "@media (max-width: 320px)" in views_a
        and "@media (max-width: 320px)" in views_b
        and "@media (max-width: 320px)" in views_c
        and "overflow-x: auto" in views_b
        and "overflow: auto" in views_c
    )
    c.check("css.reflow_320_and_200_percent", reflow_ok, "breakpoints, min-width 0, overflow-wrap, internal scroll regions")
    c.check(
        "css.aria_current_rules",
        '[aria-current="page"]' in components
        and '[aria-current="page"]' in views_a
        and '[aria-current="page"]' in views_b,
        "aria-current styling present",
    )
    c.check(
        "css.no_control_element_selectors",
        not any(
            re.search(r"\b(?:form|button|input|select|textarea)\b", _strip_css_comments(css), re.I)
            for css in all_css.values()
        ),
        "no mutation form control selectors in CSS",
    )
    c.check(
        "css.no_external_resources",
        not any(
            re.search(r"@import\b|@font-face\b|url\s*\(|https?://", css, re.I)
            for css in all_css.values()
        ),
        "no @import/@font-face/url()/http URLs in CSS",
    )


def _check_contrast(c: CheckCollector) -> None:
    base = _read("dashboard/static/css/base.css")
    tokens = _parse_base_tokens(base)
    required_tokens = [
        "color-bg",
        "color-surface",
        "color-surface-alt",
        "color-text",
        "color-text-muted",
        "color-focus",
        "color-link",
        "color-link-hover",
        "color-accent",
        "color-readonly-bg",
        "color-readonly-fg",
        "color-localhost-bg",
        "color-localhost-fg",
    ]
    missing = [name for name in required_tokens if name not in tokens]
    c.check("contrast.tokens_present", not missing, ", ".join(missing))
    if missing:
        return
    failures: list[str] = []
    minimum = 99.0

    def check_pair(label: str, fg: str, bg: str, threshold: float = 4.5) -> None:
        nonlocal minimum
        ratio = _contrast_ratio(tokens[fg], tokens[bg])
        minimum = min(minimum, ratio)
        if ratio < threshold:
            failures.append(f"{label} {ratio:.2f} < {threshold}")

    for fg in ("color-text", "color-text-muted"):
        for bg in ("color-bg", "color-surface", "color-surface-alt"):
            check_pair(f"{fg}/{bg}", fg, bg)
    for bg in ("color-bg", "color-surface", "color-surface-alt"):
        check_pair(f"color-link/{bg}", "color-link", bg)
        check_pair(f"color-link-hover/{bg}", "color-link-hover", bg)
    check_pair("readonly", "color-readonly-fg", "color-readonly-bg")
    check_pair("localhost", "color-localhost-fg", "color-localhost-bg")
    for tone in CONTRAST_TONES:
        fg = f"tone-{tone}-fg"
        bg = f"tone-{tone}-bg"
        if fg not in tokens or bg not in tokens:
            failures.append(f"missing tone token {tone}")
            continue
        check_pair(f"tone-{tone}", fg, bg)
    if "color-accent" in tokens:
        ratio = _contrast_ratio("#ffffff", tokens["color-accent"])
        minimum = min(minimum, ratio)
        if ratio < 4.5:
            failures.append(f"white/accent {ratio:.2f} < 4.5")
    c.check(
        "contrast.text_tokens_aa",
        not failures,
        f"min_ratio={minimum:.2f}; " + "; ".join(failures[:8]),
    )
    focus_ratios = {
        bg: _contrast_ratio(tokens["color-focus"], tokens[bg])
        for bg in ("color-bg", "color-surface", "color-surface-alt")
    }
    c.check(
        "contrast.focus_non_text_3to1",
        all(ratio >= 3.0 for ratio in focus_ratios.values()),
        ", ".join(f"{key}={value:.2f}" for key, value in focus_ratios.items()),
    )


def _check_shell_script_contracts(c: CheckCollector) -> None:
    app_js = _read("dashboard/static/js/app.mjs")
    router_js = _read("dashboard/static/js/router.mjs")
    state_js = _read("dashboard/static/js/state.mjs")
    sse_js = _read("dashboard/static/js/sse-client.mjs")
    activity_js = _read("dashboard/static/js/views/activity.mjs")

    skip_tokens = {
        "fragment_handler": "handleFragmentAnchorClick" in app_js and "preventDefault" in app_js,
        "focus_main": "focusElement(target)" in app_js and '"#main-content"' not in app_js,
        "route_hash_filter": "export function isRouteHash" in router_js
        and "if (!isRouteHash(input))" in router_js
        and "if (!isRouteHash(actual))" in router_js,
        "click_listener_cleanup": 'removeEventListener("click", onDocumentClick)' in app_js,
    }
    c.check(
        "shell.skip_link_routing_contract",
        all(skip_tokens.values()),
        ", ".join(name for name, ok in skip_tokens.items() if not ok),
    )

    connection_tokens = {
        "presentation_states": all(
            f'"{state}"' in app_js for state in ("idle", "connected", "polling", "reconnecting", "disconnected")
        ),
        "initial_idle": "let connectionState = \"idle\";" in app_js,
        "polling_message": "Live stream unavailable; polling for updates automatically." in app_js
        and "Live stream unavailable; polling for updates automatically." in sse_js,
        "disconnected_stale": "Displayed data may be stale" in app_js,
        "activity_no_duplicate_banner": "Activity never renders a duplicate connection banner" in activity_js
        and "includeLiveRegion: !shellQueueMode" in activity_js,
        "shell_updates_dom": "updateConnectionDom" in app_js
        and "connection-banner-text" in app_js
        and "connection-banner" in app_js,
    }
    c.check(
        "shell.connection_banner_contract",
        all(connection_tokens.values()),
        ", ".join(name for name, ok in connection_tokens.items() if not ok),
    )

    live_tokens = {
        "polite_channel": 'ANNOUNCEMENT_CHANNEL = "polite"' in state_js,
        "initial_suppression": "suppressInitial = options.suppressInitial !== false" in state_js
        and "if (initialLoad && kind !== \"error\")" in state_js
        and "function completeInitialLoad" in state_js,
        "coalescing": "coalesceKey" in state_js
        and "announceRefresh" in state_js
        and "existingIndex >= 0" in state_js
        and "coalesced += 1" in state_js,
        "throttle_bounded": "minIntervalMs" in state_js
        and "maxQueue" in state_js
        and "queue.length >= maxQueue" in state_js,
        "connection_dedupe": "lastAnnouncedConnection" in state_js
        and "normalized === connectionState" in state_js,
        "shell_announcer": "createShellAnnouncer" in app_js
        and "queueMicrotask" in app_js
        and "completeInitialLoadOnce" in app_js
        and 'shellAnnouncer.setLiveRegion(byId("shell-live-region"))' in app_js,
        "activity_shell_queue": "createShellBackedActivityAnnouncer" in activity_js
        and "shellQueueMode" in activity_js
        and "announceRefresh" in activity_js,
    }
    c.check(
        "shell.aria_live_coalescing_contract",
        all(live_tokens.values()),
        ", ".join(name for name, ok in live_tokens.items() if not ok),
    )

    nav_tokens = {
        "project_switcher_current": 'attrs["aria-current"] = "page"' in app_js,
        "tabs_current": "renderProjectTabs" in app_js
        and app_js.count('attrs["aria-current"] = "page"') >= 1
        and '"aria-current": "page"' in app_js,
        "breadcrumb_current": 'addItem([routesCore.getViewLabel(route.view)], {' in app_js
        and '"aria-current": "page"' in app_js,
        "routes_all_views": all(
            f'"{view}"' in _read("dashboard/static/js/routes.mjs")
            for view in ("overview", "health", "model-lock", "agents", "delegations", "activity", "documents")
        )
        and "PROJECT_VIEWS" in _read("dashboard/static/js/routes.mjs"),
        "switcher_keyboard_links": 'createLink(documentRef' in app_js
        and '"aria-label": "Project switcher"' in app_js,
    }
    c.check(
        "shell.nav_aria_current_contract",
        all(nav_tokens.values()),
        ", ".join(name for name, ok in nav_tokens.items() if not ok),
    )

    c.check(
        "shell.static_no_inline_resources",
        "prefers-reduced-motion" not in app_js and "document.cookie" not in app_js,
        "no storage/cookie helpers claimed",
    )


def _check_views_static(c: CheckCollector) -> None:
    view_files = {name: _read(VIEWS_DIR / name) for name in PHASE2_VIEW_FILES}
    expected_root = {
        "projects.mjs": "projects-view",
        "project.mjs": "project-view",
        "health.mjs": "health-view",
        "model-lock.mjs": "model-lock-view",
        "agents.mjs": "agents-view",
        "delegations.mjs": "delegations-view",
        "activity.mjs": "activity-view",
        "documents.mjs": "documents-view",
    }
    expected_heading = {
        "projects.mjs": ('"h2"', "projects-view-heading"),
        "project.mjs": ('"h2"', "project-view-heading"),
        "health.mjs": ('"h2"', "health-view-heading"),
        "model-lock.mjs": ('"h2"', "model-lock-view-heading"),
        "agents.mjs": ('"h2"', "agents-view-heading"),
        "delegations.mjs": ('"h2"', "delegations-view-heading"),
        "activity.mjs": ('"h2"', "activity-view-heading"),
        "documents.mjs": ('"h2"', "documents-view-heading"),
    }
    style_call = {
        "projects.mjs": "ensureViewStylesheet",
        "project.mjs": "ensureViewStylesheet",
        "health.mjs": "ensureViewStylesheet",
        "model-lock.mjs": "ensureViewsBStylesheet",
        "agents.mjs": "ensureViewsBStylesheet",
        "delegations.mjs": "ensureViewsBStylesheet",
        "activity.mjs": "ensureViewsCStylesheet",
        "documents.mjs": "ensureViewsCStylesheet",
    }
    failures: list[str] = []
    for name, source in view_files.items():
        root_role = expected_root[name]
        heading_tag, heading_id = expected_heading[name]
        if f'"data-role": "{root_role}"' not in source and f'"data-role": "{root_role}"' not in source.replace("'", '"'):
            # Some views build data-role via helpers; verify role literal and root role association.
            if f'"{root_role}"' not in source:
                failures.append(f"{name}:missing-root-role")
        heading_ok = (heading_tag in source and heading_id in source) or (
            heading_id in source and ("renderGroupHeader" in source or "renderViewHeader" in source)
        )
        if not heading_ok:
            failures.append(f"{name}:missing-h2-heading")
        if '"aria-labelledby"' not in source:
            failures.append(f"{name}:missing-aria-labelledby")
        if "export async function mount" not in source:
            failures.append(f"{name}:missing-mount")
        if "VIEW_STYLESHEET" not in source or style_call[name] not in source:
            failures.append(f"{name}:missing-stylesheet-loader")
        if "resolveApiGet" not in source:
            failures.append(f"{name}:missing-api-seam")
        if "domCore.createElement" not in source and "createElement" not in source:
            failures.append(f"{name}:missing-safe-dom")
        if "apiGet" not in source and name != "documents.mjs":
            failures.append(f"{name}:missing-readonly-api")
    c.check("views.phase2_structure", not failures, "; ".join(failures[:12]))

    c.check(
        "views.no_direct_writes_or_mutation",
        all(
            token not in source
            for source in view_files.values()
            for token in (
                "localStorage",
                "sessionStorage",
                "document.cookie",
                "method: \"POST\"",
                "method: \"PUT\"",
                "method: \"PATCH\"",
                "method: \"DELETE\"",
            )
        ),
        "no storage/cookies/mutating HTTP methods in views",
    )

    control_helpers = {
        "projects.mjs": ("createRetryButton", "va-retry"),
        "model-lock.mjs": ("createRetryAction", "vb-action"),
        "activity.mjs": ("createControlButton", "vc-control"),
    }
    helper_problems: list[str] = []
    for name, (fn_name, class_name) in control_helpers.items():
        source = view_files[name]
        start = source.find(f"export function {fn_name}")
        if start < 0:
            helper_problems.append(f"{name}:missing-{fn_name}")
            continue
        snippet = source[start : start + 1800]
        if not all(
            token in snippet
            for token in (
                'type: "button"',
                '"data-role": role',
                "text: label",
                'return domCore.createElement("button"',
            )
        ):
            helper_problems.append(f"{name}:{fn_name}-not-labelled-type-button")
        if class_name not in snippet:
            helper_problems.append(f"{name}:{fn_name}-class")
    c.check("views.control_helpers_accessible", not helper_problems, "; ".join(helper_problems))

    button_sites: list[str] = []
    for name, source in view_files.items():
        count = len(re.findall(r'createElement\(\s*"button"', source))
        if count:
            button_sites.append(f"{name}:{count}")
    c.check(
        "views.button_creation_only_in_helpers",
        set(button_sites) == {"projects.mjs:1", "model-lock.mjs:1", "activity.mjs:1"},
        ", ".join(button_sites),
    )

    root_roles = ("project-view", "projects-view", "health-view", "model-lock-view", "agents-view", "delegations-view", "activity-view", "documents-view")
    c.check(
        "views.distinct_phase2_roots",
        all(any(role in source for source in view_files.values()) for role in root_roles),
        "all eight Phase 2 view roots present",
    )


def _check_mutation_boundary(c: CheckCollector) -> None:
    paths = _paths()
    prod_texts = {
        **{"index.html": _read(paths["index"])},
        **{path.name: _read(path) for path in paths["css"]},
        **{path.name: _read(path) for path in paths["core_js"]},
        **{path.name: _read(path) for path in paths["views"]},
    }
    all_js = "\n".join(_read(path) for path in (*paths["core_js"], *paths["views"]))
    html_text = prod_texts["index.html"]
    forbidden_js = [
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "new Function",
    ]
    remaining = [token for token in forbidden_js if token in all_js]
    if re.search(r"(?<![A-Za-z0-9_])eval\s*\(", all_js):
        remaining.append("eval(")
    c.check("mutation.no_unsafe_sinks", not remaining, ", ".join(remaining))
    c.check(
        "mutation.html_no_form_controls",
        re.search(r"<(?:form|button|input|select|textarea)\b", html_text, re.I) is None
        and not re.search(
            r"type\s*=\s*[\"']submit[\"']|formaction|method\s*=\s*[\"']post[\"']|\baction\s*=",
            html_text,
            re.I,
        ),
        "no form/button/submit controls in shell HTML",
    )
    labels = re.findall(r"<button[^>]*>([\s\S]*?)</button>", html_text, re.I)
    c.check("mutation.html_no_action_buttons", not labels, f"buttons={len(labels)}")
    js_control_tags = re.findall(
        r"createElement\(\s*[\"'](?:form|input|select|textarea)[\"']", all_js
    )
    c.check("mutation.js_no_form_control_creation", not js_control_tags, f"found={len(js_control_tags)}")
    mutating_methods = re.findall(
        r"(?:method|type)\s*:\s*[\"'](?:POST|PUT|PATCH|DELETE|submit)[\"']", all_js
    ) + re.findall(r"[\"'](?:POST|PUT|PATCH|DELETE)[\"']", all_js)
    c.check("mutation.no_mutating_methods", not mutating_methods, ", ".join(mutating_methods[:6]))
    # Retry is an allowed read-only refetch action; mutation verbs are not.
    action_labels = re.findall(
        r"(?:label|text)\s*:\s*[\"'](?:Approve|Deny|Start|Stop|Delete|Submit|Abort|Replan|Block|Unblock|Grant|Migrate)\b",
        all_js,
    )
    c.check(
        "mutation.no_action_labels",
        not action_labels,
        ", ".join(action_labels[:6]),
    )
    # Read-only retry/refetch controls are explicitly allowed; verify they are
    # only admitted through the type=button helpers.
    c.check(
        "mutation.readonly_controls_only",
        all(
            token in all_js
            for token in ('type: "button"', '"data-role": role', "createControlButton", "createRetryAction", "createRetryButton")
        )
        and not re.search(r"createElement\(\s*[\"']form[\"']", all_js),
        "only labelled type=button read-only retry/refetch/filter controls",
    )
    c.check(
        "mutation.no_orchctl_control_paths",
        not re.search(r"/api/[^\"'\s]*(?:approve|grant|migrate|replan|abort|start|stop|retry|unblock|assign)", all_js, re.I),
        "no control API paths or orchctl invocation in frontend",
    )


def _check_freshness_and_limitations(c: CheckCollector) -> None:
    format_js = _read("dashboard/static/js/format.mjs")
    app_js = _read("dashboard/static/js/app.mjs")
    projects_js = _read("dashboard/static/js/views/projects.mjs")
    project_js = _read("dashboard/static/js/views/project.mjs")
    health_js = _read("dashboard/static/js/views/health.mjs")
    model_lock_js = _read("dashboard/static/js/views/model-lock.mjs")
    agents_js = _read("dashboard/static/js/views/agents.mjs")
    delegations_js = _read("dashboard/static/js/views/delegations.mjs")
    activity_js = _read("dashboard/static/js/views/activity.mjs")
    documents_js = _read("dashboard/static/js/views/documents.mjs")

    freshness_tokens = {
        "nine_states": all(f'"{state}"' in format_js for state in EXPECTED_FRESHNESS_STATES),
        "meta_icon_label_tone": "FRESHNESS_META" in format_js
        and all(f"{state}: Object.freeze" in format_js for state in EXPECTED_FRESHNESS_STATES)
        and "icon:" in format_js
        and "tone:" in format_js,
        "reason_and_evidence": "formatFreshnessReason" in format_js
        and "Last evidence:" in format_js
        and "No evidence timestamp" in format_js
        and "reason:" in format_js
        and "evidenceLabel" in format_js,
        "aria_label": "ariaLabel" in format_js
        and "Freshness ${state}" in format_js
        and "limitation ? ` ${limitation}`" in format_js,
        "active_not_liveness": "ACTIVE means fresh evidence within the active time window, not proven process liveness" in format_js
        and "IN_PROGRESS alone never implies ACTIVE" in format_js
        and "ACTIVE_NOT_LIVENESS_LIMITATION" in format_js,
        "verified_limitation": "VERIFIED means OpenCode dispatch/runtime metadata matched the lock, not provider-side attestation" in format_js,
        "derived_gate_limitation": "Derived view; authoritative lifecycle and gate enforcement remain in orchestration/orchctl.py" in format_js,
    }
    c.check(
        "freshness.format_semantics",
        all(freshness_tokens.values()),
        ", ".join(name for name, ok in freshness_tokens.items() if not ok),
    )

    surface_tokens = {
        "app_surface": "renderFreshnessSurface" in app_js
        and "Reason: ${formatted.reason}" in app_js
        and "formatted.evidenceLabel" in app_js
        and "ACTIVE_NOT_LIVENESS_LIMITATION" in app_js
        and 'role: "img"' in app_js
        and '"aria-label": formatted.ariaLabel' in app_js
        and 'text: formatted.icon' in app_js,
        "shared_summary_rows": "buildFreshnessSummaryRows" in projects_js
        and "Summary evaluated at:" in projects_js
        and "No evidence timestamp" in projects_js
        and "timestampIsSummary" in projects_js
        and "omitSummaryTimestamp" in projects_js
        and "renderFreshnessSummarySection" in projects_js
        and 'data-role": "freshness-limitation"' in projects_js.replace("'", '"')
        and "formatted.limitation || formatCore.ACTIVE_NOT_LIVENESS_LIMITATION" in app_js,
        "row_icon_aria": "renderFreshnessRow" in projects_js
        and 'role: "img"' in projects_js
        and '"aria-label": ariaLabel' in projects_js
        and 'text: cleanText(safeRow.icon' in projects_js,
        "views_b_freshness_block": "renderFreshnessBlock" in model_lock_js
        and "formatCore.formatFreshness" in model_lock_js
        and "Reason: ${cleanText(formatted.reason" in model_lock_js
        and "formatted.evidenceLabel" in model_lock_js
        and "ACTIVE_NOT_LIVENESS_LIMITATION" in model_lock_js
        and 'role: "img"' in model_lock_js
        and "formatted.ariaLabel" in model_lock_js,
        "projects_overview_surface": "renderFreshnessSummarySection" in projects_js
        and "ACTIVE_NOT_LIVENESS_LIMITATION" in projects_js
        and "LIGHTWEIGHT_LIMITATION" in projects_js,
        "project_detail_surface": "renderFreshnessSummarySection" in project_js
        and "ACTIVE_NOT_LIVENESS_LIMITATION" in project_js
        and "VERIFIED_LIMITATION" in project_js
        and "DERIVED_AUTHORITY_LIMITATION" in project_js,
        "health_surface": "renderFreshnessSummarySection" in health_js
        and "ACTIVE_NOT_LIVENESS_LIMITATION" in health_js
        and "VERIFIED_LIMITATION" in health_js
        and "orchestration/orchctl.py" in health_js,
        "agents_surface": "renderFreshnessBlock" in agents_js
        and "VERIFIED_LIMITATION" in agents_js
        and "renderTaskUsageCard" in agents_js,
        "delegations_limitations": "PROTOCOL_PARENTAGE_LIMITATION" in delegations_js
        or "formatCore.PROTOCOL_PARENTAGE_LIMITATION" in delegations_js,
        "activity_limitation": "ACTIVITY_LIMITATION" in activity_js
        and "not a second event store" in activity_js,
        "documents_derived_limitation": "DERIVED_DOCUMENT_LIMITATION" in documents_js
        and "canonical state.json and structured endpoints remain authoritative" in documents_js,
        "documents_heading_offset": "DOCUMENT_READER_HEADING_OFFSET = 3" in documents_js
        and "headingOffset: DOCUMENT_READER_HEADING_OFFSET" in documents_js
        and 'createElement("h4"' in documents_js
        and 'data-role": "document-content-label"' in documents_js.replace("'", '"'),
        "markdown_heading_clamp": "headingOffset" in _read("dashboard/static/js/markdown.mjs")
        and "Math.min(6" in _read("dashboard/static/js/markdown.mjs"),
    }
    c.check(
        "freshness.surface_and_limitations_contract",
        all(surface_tokens.values()),
        ", ".join(name for name, ok in surface_tokens.items() if not ok),
    )
    c.check(
        "limitations.shared_visible_legend_and_footer",
        "ACTIVE means fresh evidence within the active time window, not proven process liveness" in _read("dashboard/static/index.html")
        or "evidence-age based, not live liveness" in _read("dashboard/static/index.html"),
        "visible footer/legend limitations",
    )
    c.check(
        "limitations.contextual_in_view_sources",
        all(
            phrase in source
            for source, phrase in (
                (project_js, "verifiedLimitation"),
                (health_js, "verifiedLimitation"),
                (model_lock_js, "verifiedLimitation"),
                (agents_js, "verifiedLimitation"),
                (delegations_js, "verifiedLimitation"),
                (projects_js, "lightweightNote"),
                (documents_js, "derivedLabel"),
            )
        ),
        "each view surfaces contextual limitation fields",
    )


def _check_documents_and_focus(c: CheckCollector) -> None:
    documents_js = _read("dashboard/static/js/views/documents.mjs")
    markdown_js = _read("dashboard/static/js/markdown.mjs")
    base_css = _read("dashboard/static/css/base.css")
    layout_css = _read("dashboard/static/css/layout.css")
    c.check(
        "documents.heading_hierarchy_static",
        "DOCUMENT_READER_HEADING_OFFSET = 3" in documents_js
        and "headingOffset: DOCUMENT_READER_HEADING_OFFSET" in documents_js
        and 'createElement("h4"' in documents_js
        and 'data-role": "document-content-label"' in documents_js.replace("'", '"')
        and "headingOffset" in markdown_js
        and "Math.min(6" in markdown_js,
        "reader title h4, content offset 3 clamped to h6, non-heading content label",
    )
    tabindex_values = re.findall(
        r'tabindex["\']?\s*[:=]\s*["\']?([+-]?\d+)',
        "\n".join(
            [
                _read("dashboard/static/index.html"),
                *(_read(path) for path in _paths()["core_js"]),
                *(_read(path) for path in _paths()["views"]),
            ]
        ),
    )
    c.check(
        "focus.no_positive_tabindex",
        all(int(value) <= 0 for value in tabindex_values),
        f"values={sorted(set(tabindex_values))}",
    )
    c.check(
        "focus.native_controls_no_trap_script",
        "keydown" not in "\n".join(_read(path) for path in _paths()["core_js"] + _paths()["views"])
        or all(
            token not in _read(path)
            for path in _paths()["views"]
            for token in ("preventDefault() // trap", "focusTrap", "tabindex=\"1\"")
        ),
        "native controls; no custom keyboard trap implementation",
    )
    c.check(
        "focus.visible_outline_and_skip_transform",
        ":focus-visible" in base_css
        and ".skip-link:focus" in layout_css
        and "transform: translateY(var(--space-2))" in layout_css,
        "skip link visible on focus and global focus outline",
    )


def _check_cases_regression(c: CheckCollector) -> None:
    shell_cases = _read(CASES_DIR / "shell.cases.mjs")
    views_a_cases = _read(CASES_DIR / "views-a.cases.mjs")
    views_b_cases = _read(CASES_DIR / "views-b.cases.mjs")
    views_c_cases = _read(CASES_DIR / "views-c.cases.mjs")
    views_d_cases = _read(CASES_DIR / "views-d.cases.mjs")
    markdown_cases = _read(CASES_DIR / "markdown.cases.mjs")
    checks: dict[str, tuple[bool, str]] = {
        "cases.skip_link_routing": (
            all(
                token in shell_cases
                for token in ("isRouteHash", "skip-link", "#main-content", "#section-note", "Unknown route")
            ),
            "skip-link/fragment route preservation",
        ),
        "cases.connection_banner_states": (
            all(
                token in shell_cases
                for token in (
                    "Live updates idle",
                    "Live stream unavailable; polling for updates automatically.",
                    "Live updates disconnected",
                    "data-connection",
                    "connection-banner",
                )
            ),
            "connection state/banner transitions",
        ),
        "cases.shell_live_region_coalescing": (
            all(
                token in shell_cases
                for token in (
                    "shell-live-region",
                    "aria-live",
                    "aria-atomic",
                    "suppressedInitial",
                    "coalesced",
                    "dropped",
                )
            ),
            "shell live region initial suppression/coalescing",
        ),
        "cases.aria_current_nav": (
            all(
                token in shell_cases for token in ("aria-current", "Project switcher", "renderProjectTabs", "renderBreadcrumb")
            ),
            "aria-current navigation",
        ),
        "cases.css_focus_reduced_motion_reflow": (
            all(
                token in shell_cases for token in ("focus-visible", "prefers-reduced-motion", "320px", "min-width: 0")
            ),
            "focus-visible/reduced-motion/320px CSS cases",
        ),
        "cases.freshness_summary_wording": (
            all(
                token in views_a_cases
                for token in ("Summary evaluated at:", "No evidence timestamp", "freshness-limitation", "ACTIVE")
            ),
            "freshness summary wording/zero-count omission",
        ),
        "cases.freshness_surface_aria": (
            all(
                token in views_a_cases or token in views_b_cases
                for token in ("aria-label", "reason", "evidence", "limitation")
            ),
            "freshness surface aria/reason/evidence/limitation",
        ),
        "cases.views_b_verification_limitations": (
            all(token in views_b_cases for token in ("dispatch-level", "VERIFIED", "protocol", "Model lock")),
            "VERIFIED dispatch-level and protocol limitations",
        ),
        "cases.views_c_shell_queue_and_caps": (
            all(
                token in views_c_cases
                for token in ("activity-connection-banner", "activity-live-region", "shell", "MAX_RETAINED_EVENTS")
            ),
            "activity shell queue/no duplicate region/caps",
        ),
        "cases.documents_heading_hierarchy": (
            all(token in views_d_cases for token in ("monotonic", "Project revision", "Document content"))
            and "DOCUMENT_READER_HEADING_OFFSET" in _read(NODE_TESTS_DIR / "views-d.test.mjs"),
            "reader heading hierarchy and revision integration",
        ),
        "cases.markdown_heading_offset": (
            "headingOffset" in markdown_cases and "heading" in markdown_cases,
            "markdown heading offset cases",
        ),
        "cases.views_no_mutation_controls": (
            all("mutation" in source or "no mutation" in source for source in (shell_cases, views_a_cases, views_b_cases, views_c_cases)),
            "no-mutation-controls cases",
        ),
        "cases.no_unsafe_dom_sinks": (
            "innerHTML" in shell_cases
            and "external URLs" in shell_cases
            and "no mutation controls" in shell_cases,
            "unsafe sink/external URL/mutation regression cases",
        ),
    }
    failures = [name for name, (ok, _detail) in checks.items() if not ok]
    detail = ", ".join(failures)
    if failures:
        missing_tokens = []
        token_checks = {
            "cases.skip_link_routing": (shell_cases, ("isRouteHash", "skip-link", "#main-content", "#section-note", "Unknown route")),
            "cases.connection_banner_states": (shell_cases, ("Live updates idle", "Live stream unavailable; polling for updates automatically.", "Live updates disconnected", "data-connection", "connection-banner")),
            "cases.shell_live_region_coalescing": (shell_cases, ("shell-live-region", "aria-live", "aria-atomic", "suppressedInitial", "coalesced", "dropped")),
            "cases.aria_current_nav": (shell_cases, ("aria-current", "Project switcher", "renderProjectTabs", "renderBreadcrumb")),
            "cases.css_focus_reduced_motion_reflow": (shell_cases, ("focus-visible", "prefers-reduced-motion", "320px", "min-width: 0")),
            "cases.freshness_summary_wording": (views_a_cases, ("Summary evaluated at:", "No evidence timestamp", "freshness-limitation", "ACTIVE")),
            "cases.freshness_surface_aria": (views_a_cases + views_b_cases, ("aria-label", "reason", "evidence", "limitation")),
            "cases.views_b_verification_limitations": (views_b_cases, ("dispatch-level", "VERIFIED", "protocol", "Model lock")),
            "cases.views_c_shell_queue_and_caps": (views_c_cases, ("activity-connection-banner", "activity-live-region", "shell", "MAX_RETAINED_EVENTS")),
            "cases.documents_heading_hierarchy": (views_d_cases, ("monotonic", "Project revision", "Document content")),
            "cases.markdown_heading_offset": (markdown_cases, ("headingOffset", "heading")),
            "cases.views_no_mutation_controls": (shell_cases + views_a_cases + views_b_cases + views_c_cases, ("mutation",)),
            "cases.no_unsafe_dom_sinks": (shell_cases, ("innerHTML", "external URLs", "no mutation controls")),
        }
        for name in failures:
            if name in token_checks:
                haystack, tokens = token_checks[name]
                missing_tokens.extend(f"{name}:{token}" for token in tokens if token not in haystack)
        detail = ", ".join(failures) + (" [" + "; ".join(missing_tokens) + "]" if missing_tokens else "")
    c.check("cases.regression_evidence", not failures, detail)
    wrappers = _paths()["node"]
    missing = [str(path.relative_to(REPO_ROOT)) for path in wrappers if not path.is_file()]
    c.check("cases.node_wrappers_present", not missing, ", ".join(missing))


def _check_preflight(c: CheckCollector) -> None:
    report = _preflight_report()
    c.check(
        "preflight.read_only_probe",
        report.get("tool") == "dashboard-preflight"
        and report.get("read_only") is True
        and report.get("installs_performed") is False
        and report.get("network_used") is False
        and report.get("writes_performed") is False,
        "read-only probe; no installs/network/writes",
    )
    node = report.get("node", {})
    c.check(
        "preflight.q001_node",
        report.get("questions", {}).get("Q-001", {}).get("status") == "ANSWERED"
        and node.get("available") is True
        and node.get("test_runner_available") is True
        and (node.get("major") or 0) >= 20,
        f"node={node.get('version')} major={node.get('major')}",
    )
    q2 = report.get("questions", {}).get("Q-002", {})
    evidence = q2.get("evidence", {})
    browser = report.get("browser", {})
    a11y = report.get("a11y", {})
    c.check(
        "preflight.q002_answered_honestly",
        q2.get("status") == "ANSWERED"
        and isinstance(evidence.get("browser_found"), list)
        and isinstance(evidence.get("a11y_found"), list)
        and evidence.get("headless_browser_available") == browser.get("available_any")
        and evidence.get("a11y_tool_available") == a11y.get("available_any"),
        f"browsers={browser.get('found')} a11y={a11y.get('found')} playwright={evidence.get('playwright_python_module')}",
    )
    candidates = browser.get("candidates", {})
    browser_versions = {
        name: (info or {}).get("version")
        for name, info in candidates.items()
        if (info or {}).get("available")
    }
    c.check(
        "preflight.environment",
        True,
        f"python={platform.python_version()} system={platform.system()} {platform.release()} node={node.get('version')} browsers={browser_versions} a11y_tools={a11y.get('found')}",
    )
    harness = REPO_ROOT / "dashboard" / "tests" / "frontend" / "run_browser_harness.py"
    harness_text = _read(harness)
    harness_html = _read(REPO_ROOT / "dashboard" / "tests" / "frontend" / "browser_harness.html")
    c.check(
        "preflight.restricted_harness_available",
        harness.is_file()
        and 'LOOPBACK_BIND_HOSTS = ("127.0.0.1", "::1")' in harness_text
        and 'ALLOWED_METHODS = ("GET", "HEAD")' in harness_text
        and "DEFAULT_FIXTURE_ALLOWLIST" in harness_text
        and "testkit.mjs" in harness_html
        and not re.search(r"https?://|<script[^>]*>[^<]+</script>|\son[a-z]+\s*=", harness_html, re.I),
        "restricted loopback harness present and static-clean",
    )


# --------------------------------------------------------------------------- Node wrapper execution


def _run_node_wrappers(c: CheckCollector) -> None:
    report = _preflight_report()
    node_info = report.get("node", {})
    node_path = shutil.which("node") if node_info.get("available") else None
    wrappers = [str(path.relative_to(REPO_ROOT)) for path in _paths()["node"]]
    if not node_path or not node_info.get("test_runner_available"):
        c.skip("node.wrappers_executed", "Node >=20 unavailable in preflight; restricted browser harness fallback applies")
        return
    try:
        completed = subprocess.run(
            [node_path, "--test", *wrappers],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
            shell=False,
            env=_child_process_env(),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        c.check("node.wrappers_executed", False, f"node test runner failed to execute: {exc}")
        return
    output = (completed.stdout or "") + (completed.stderr or "")
    counts = {}
    for label in ("tests", "pass", "fail", "cancelled", "skipped", "todo"):
        match = re.search(rf"(?:^|\n)\s*(?:ℹ|#)\s+{label}\s+(\d+)", output)
        if match:
            counts[label] = int(match.group(1))
    if not counts.get("tests"):
        match = re.search(r"tests\s+(\d+)\s+pass\s+(\d+)\s+fail\s+(\d+)", output)
        if match:
            counts = {"tests": int(match.group(1)), "pass": int(match.group(2)), "fail": int(match.group(3))}
    c.check(
        "node.wrappers_executed",
        completed.returncode == 0 and counts.get("fail") == 0 and counts.get("tests", 0) >= 117,
        f"exit={completed.returncode} {counts} node={node_info.get('version')}",
    )
    c.check(
        "node.wrappers_pass_count",
        counts.get("pass") == counts.get("tests") and counts.get("tests", 0) >= 117,
        json.dumps(counts, sort_keys=True),
    )


# --------------------------------------------------------------------------- Chromium CDP client


class WebSocketError(RuntimeError):
    pass


class MinimalWebSocket:
    """Minimal RFC 6455 client sufficient for loopback CDP commands."""

    def __init__(self, url: str, timeout: float = 15.0) -> None:
        parsed = urllib.parse.urlsplit(url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 80
        path = parsed.path + (("?" + parsed.query) if parsed.query else "")
        self._sock = socket.create_connection((host, port), timeout=timeout)
        self._sock.settimeout(timeout)
        self._buffer = b""
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        request = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self._sock.sendall(request.encode("ascii"))
        header = b""
        while b"\r\n\r\n" not in header:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise WebSocketError("websocket handshake closed")
            header += chunk
        head, rest = header.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise WebSocketError(f"websocket handshake rejected: {head[:120]!r}")
        self._buffer = rest

    def send_text(self, text: str) -> None:
        payload = text.encode("utf-8")
        mask = os.urandom(4)
        header = bytearray([0x81])
        if len(payload) < 126:
            header.append(0x80 | len(payload))
        elif len(payload) < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack(">H", len(payload)))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack(">Q", len(payload)))
        header.extend(mask)
        masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
        self._sock.sendall(bytes(header) + masked)

    def _read_exact(self, count: int) -> bytes:
        while len(self._buffer) < count:
            chunk = self._sock.recv(max(4096, count - len(self._buffer)))
            if not chunk:
                raise WebSocketError("websocket closed")
            self._buffer += chunk
        result, self._buffer = self._buffer[:count], self._buffer[count:]
        return result

    def recv_text(self) -> str:
        while True:
            first, second = self._read_exact(2)
            opcode = first & 0x0F
            length = second & 0x7F
            if length == 126:
                length = struct.unpack(">H", self._read_exact(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self._read_exact(8))[0]
            masked = bool(second & 0x80)
            mask = self._read_exact(4) if masked else None
            payload = self._read_exact(length)
            if mask is not None:
                payload = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
            if opcode == 0x9:  # ping -> pong
                pong_mask = os.urandom(4)
                pong = bytes([0x8A, 0x80 | len(payload)]) + pong_mask
                pong += bytes(byte ^ pong_mask[index % 4] for index, byte in enumerate(payload))
                self._sock.sendall(pong)
                continue
            if opcode == 0x8:
                raise WebSocketError("websocket closed by peer")
            if opcode == 0x1:
                return payload.decode("utf-8")
            # Ignore binary/pong/continuation frames not used by CDP JSON.

    def close(self) -> None:
        try:
            self._sock.close()
        except OSError:
            pass


class CDPClient:
    def __init__(self, ws: MinimalWebSocket) -> None:
        self.ws = ws
        self._next_id = 0

    def call(self, method: str, params: dict[str, Any] | None = None, timeout: float = 30.0) -> dict[str, Any]:
        self._next_id += 1
        message_id = self._next_id
        self.ws.send_text(
            json.dumps({"id": message_id, "method": method, "params": params or {}})
        )
        deadline = time.time() + timeout
        while True:
            remaining = deadline - time.time()
            if remaining <= 0:
                raise WebSocketError(f"CDP timeout waiting for {method}")
            self.ws._sock.settimeout(max(0.1, remaining))
            message = json.loads(self.ws.recv_text())
            if message.get("id") == message_id:
                if "error" in message:
                    raise WebSocketError(f"CDP {method} error: {message['error']}")
                return message.get("result", {})


def _cdp_evaluate(
    cdp: CDPClient,
    expression: str,
    *,
    await_promise: bool = False,
    timeout: float = 15.0,
) -> Any:
    result = cdp.call(
        "Runtime.evaluate",
        {
            "expression": expression,
            "returnByValue": True,
            "awaitPromise": await_promise,
        },
        timeout=timeout,
    )
    if "exceptionDetails" in result:
        raise RuntimeError(f"page evaluation failed: {result['exceptionDetails']}")
    return result.get("result", {}).get("value")


def _cdp_press_key(cdp: CDPClient, key: str, code: str, virtual_key: int, modifiers: int = 0) -> None:
    for event_type in ("keyDown", "keyUp"):
        params: dict[str, Any] = {
            "type": event_type,
            "key": key,
            "code": code,
            "windowsVirtualKeyCode": virtual_key,
            "nativeVirtualKeyCode": virtual_key,
            "modifiers": modifiers,
        }
        cdp.call("Input.dispatchKeyEvent", params)
    time.sleep(0.03)


_FOCUS_DESCRIPTOR_JS = """(() => {
  const el = document.activeElement;
  if (!el) return null;
  const cls = typeof el.className === "string" ? el.className : "";
  return {
    tag: el.tagName.toLowerCase(),
    id: el.id || "",
    role: el.getAttribute("data-role") || "",
    cls: cls.split(/\\s+/).filter(Boolean).slice(0, 2).join("."),
    name: (el.getAttribute("aria-label") || el.textContent || "").replace(/\\s+/g, " ").trim().slice(0, 60)
  };
})()"""

_KEYBOARD_VIEWS = (
    ("overview", f"#/projects/{PROJECT_ID}/overview", "project-view"),
    ("projects", "#/projects", "projects-view"),
    ("health", f"#/projects/{PROJECT_ID}/health", "health-view"),
    ("model-lock", f"#/projects/{PROJECT_ID}/model-lock", "model-lock-view"),
    ("agents", f"#/projects/{PROJECT_ID}/agents", "agents-view"),
    ("delegations", f"#/projects/{PROJECT_ID}/delegations", "delegations-view"),
    ("activity", f"#/projects/{PROJECT_ID}/activity", "activity-view"),
    ("documents", f"#/projects/{PROJECT_ID}/documents", "documents-view"),
)


def _keyboard_walkthrough(cdp: CDPClient) -> list[dict[str, Any]]:
    """Real keyboard-only Tab/Enter walkthrough across all Phase 2 screens."""
    results: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str) -> None:
        results.append(
            {
                "name": f"browser.desktop1280.keyboard.{name}",
                "ok": bool(ok),
                "detail": detail,
            }
        )

    def focus_now() -> dict[str, Any] | None:
        value = _cdp_evaluate(cdp, _FOCUS_DESCRIPTOR_JS)
        return value if isinstance(value, dict) else None

    def reset_focus() -> None:
        _cdp_evaluate(
            cdp,
            "(() => { const a = document.activeElement; if (a && typeof a.blur === 'function') a.blur(); document.body.setAttribute('tabindex', '-1'); if (document.body && typeof document.body.focus === 'function') document.body.focus({ preventScroll: true }); window.scrollTo(0, 0); return document.activeElement === document.body; })()",
        )
        time.sleep(0.04)

    for key, hash_value, root_role in _KEYBOARD_VIEWS:
        try:
            _cdp_evaluate(cdp, f"window.__dashboardShellApp.navigate({json.dumps(hash_value)})")
            deadline = time.time() + 20
            mounted = False
            while time.time() < deadline:
                ready = _cdp_evaluate(
                    cdp,
                    f"(() => {{ const vr = document.getElementById('view-root'); return Boolean(vr && vr.querySelector('[data-role=\"{root_role}\"]') && vr.getAttribute('aria-busy') !== 'true'); }})()",
                )
                if ready:
                    mounted = True
                    break
                time.sleep(0.08)
            if not mounted:
                add(f"{key}.mounted", False, f"timeout waiting for {root_role}")
                continue
            time.sleep(0.08)
            reset_focus()
            _cdp_press_key(cdp, "Tab", "Tab", 9)
            first = focus_now()
            first_ok = bool(
                first
                and first.get("tag") == "a"
                and "skip-link" in str(first.get("cls", ""))
            )
            add(f"{key}.first_tab_skip_link", first_ok, json.dumps(first, sort_keys=True))
            if key == "overview" and first_ok:
                hash_before = _cdp_evaluate(cdp, "location.hash")
                _cdp_press_key(cdp, "Enter", "Enter", 13)
                time.sleep(0.08)
                after_enter = focus_now()
                hash_after = _cdp_evaluate(cdp, "location.hash")
                view_text = _cdp_evaluate(cdp, "document.getElementById('view-root') ? document.getElementById('view-root').textContent : ''")
                add(
                    "overview.skip_link_enter_focuses_main",
                    bool(after_enter and after_enter.get("id") == "main-content")
                    and hash_after == hash_before
                    and "Unknown route" not in str(view_text),
                    f"before={hash_before} after={hash_after} active={json.dumps(after_enter, sort_keys=True)}",
                )
                reset_focus()
                _cdp_press_key(cdp, "Tab", "Tab", 9)
            sequence: list[dict[str, Any] | None] = [focus_now()]
            for _ in range(5):
                _cdp_press_key(cdp, "Tab", "Tab", 9)
                sequence.append(focus_now())
            signatures = [
                json.dumps(item, sort_keys=True) if item else "null"
                for item in sequence
            ]
            valid = all(item is not None and item.get("tag") not in ("body", "html") for item in sequence)
            distinct = len(set(signatures))
            add(
                f"{key}.tab_sequence",
                valid and distinct >= 4,
                f"tabs={len(sequence)} distinct={distinct} sequence={signatures}",
            )
            # Shift+Tab must reverse focus order (no trap on forward movement).
            _cdp_press_key(cdp, "Tab", "Tab", 9, modifiers=8)
            reversed_focus = focus_now()
            previous_signature = signatures[-2] if len(signatures) >= 2 else None
            reversed_signature = json.dumps(reversed_focus, sort_keys=True) if reversed_focus else "null"
            add(
                f"{key}.shift_tab_reverses",
                previous_signature is not None and reversed_signature == previous_signature,
                f"expected={previous_signature} got={reversed_signature}",
            )
            # No focus trap: enough Tab presses must not stay permanently on one element.
            seen: set[str] = set()
            stuck = 0
            previous = reversed_signature
            for _ in range(24):
                _cdp_press_key(cdp, "Tab", "Tab", 9)
                current = focus_now()
                current_signature = json.dumps(current, sort_keys=True) if current else "null"
                seen.add(current_signature)
                stuck = stuck + 1 if current_signature == previous else 0
                previous = current_signature
            add(
                f"{key}.no_keyboard_trap",
                stuck < 3 and len(seen) >= 4,
                f"unique_focus_states={len(seen)} max_repeat={stuck}",
            )
        except Exception as exc:  # noqa: BLE001
            add(f"{key}.keyboard_error", False, f"{type(exc).__name__}: {exc}")
    return results


# --------------------------------------------------------------------------- browser harness JS

HARNESS_JS_TEMPLATE = r"""
const PROJECT_ID = __PROJECT_ID__;
const mode = window.innerWidth <= 340 ? "reflow320" : (window.innerWidth <= 700 ? "zoom200" : "desktop");
const results = [];
let finished = false;

function record(name, ok, detail = "") {
  const status = ok ? "PASS" : "FAIL";
  results.push({ name, status, detail: String(detail).slice(0, 900) });
  return Boolean(ok);
}
function expect(name, condition, detail = "") {
  return record(name, Boolean(condition), detail);
}
function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}
async function waitFor(label, predicate, timeout = 20000) {
  const started = Date.now();
  while (Date.now() - started < timeout) {
    try {
      const value = predicate();
      if (value) return value;
    } catch (_error) {
      // keep polling
    }
    await sleep(25);
  }
  throw new Error("timeout waiting for " + label);
}
function textOf(element) {
  return element ? String(element.textContent || "").replace(/\s+/g, " ").trim() : "";
}
function qsa(selector, root = document) {
  return Array.from(root.querySelectorAll(selector));
}
function tagOf(element) {
  return element && element.tagName ? element.tagName.toLowerCase() : "";
}
function describe(element) {
  if (!element) return "<null>";
  const tag = tagOf(element);
  const id = element.id ? "#" + element.id : "";
  const role = element.getAttribute && element.getAttribute("data-role") ? `[data-role="${element.getAttribute("data-role")}"]` : "";
  const cls = element.classList && element.classList.length ? "." + Array.from(element.classList).slice(0, 3).join(".") : "";
  return `${tag}${id}${role}${cls}`;
}
function visible(element) {
  if (!element) return false;
  if (element.closest && element.closest("[hidden]")) return false;
  const style = getComputedStyle(element);
  if (style.display === "none" || style.visibility === "hidden") return false;
  return (element.getClientRects && element.getClientRects().length > 0) || false;
}
function accessibleName(element) {
  const aria = (element.getAttribute("aria-label") || "").trim();
  if (aria) return aria;
  const labelledby = (element.getAttribute("aria-labelledby") || "").trim();
  if (labelledby) {
    const joined = labelledby.split(/\s+/).map((id) => textOf(document.getElementById(id))).filter(Boolean).join(" ");
    if (joined) return joined;
  }
  const content = textOf(element);
  if (content) return content;
  const title = (element.getAttribute("title") || "").trim();
  if (title) return title;
  const img = element.querySelector && element.querySelector("img[alt]");
  if (img && img.getAttribute("alt")) return img.getAttribute("alt");
  return "";
}
function parseColor(value) {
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
}
function blend(top, bottom) {
  const alpha = top.a;
  return {
    r: top.r * alpha + bottom.r * (1 - alpha),
    g: top.g * alpha + bottom.g * (1 - alpha),
    b: top.b * alpha + bottom.b * (1 - alpha),
    a: 1,
  };
}
function relativeLuminance(color) {
  const convert = (channel) => {
    const srgb = channel / 255;
    return srgb <= 0.04045 ? srgb / 12.92 : Math.pow((srgb + 0.055) / 1.055, 2.4);
  };
  return 0.2126 * convert(color.r) + 0.7152 * convert(color.g) + 0.0722 * convert(color.b);
}
function contrastRatio(foreground, background) {
  const lumA = relativeLuminance(foreground);
  const lumB = relativeLuminance(background);
  const lighter = Math.max(lumA, lumB);
  const darker = Math.min(lumA, lumB);
  return (lighter + 0.05) / (darker + 0.05);
}
function effectiveBackground(element) {
  let node = element;
  let pending = [];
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
}

function headingData(root) {
  return qsa("h1,h2,h3,h4,h5,h6", root)
    .filter((heading) => !heading.closest("[hidden]") && textOf(heading))
    .map((heading) => ({ level: Number(heading.tagName.slice(1)), text: textOf(heading).slice(0, 70) }));
}
function checkHeadingOutline(label, root, options = {}) {
  const headings = headingData(root);
  const problems = [];
  if (headings.length === 0) problems.push("no headings");
  if (options.expectSingleH1) {
    const count = headings.filter((heading) => heading.level === 1).length;
    if (count !== 1) problems.push(`expected 1 h1, found ${count}`);
  } else if (!options.allowH1 && headings.some((heading) => heading.level === 1)) {
    problems.push("unexpected h1 inside view");
  }
  const firstExpected = options.firstLevel || 2;
  if (options.enforceFirst !== false && headings.length > 0 && headings[0].level !== firstExpected) {
    problems.push(`first heading h${headings[0].level}, expected h${firstExpected}`);
  }
  for (let index = 1; index < headings.length; index += 1) {
    if (headings[index].level > headings[index - 1].level + 1) {
      problems.push(`skip h${headings[index - 1].level}->h${headings[index].level} before "${headings[index].text}"`);
    }
  }
  record(`${label}.heading_hierarchy`, problems.length === 0, problems.length ? problems.slice(0, 4).join("; ") : `${headings.length} headings`);
  return headings;
}

function checkLandmarks(label) {
  const header = document.querySelector("header.app-header");
  const main = document.querySelector("main#main-content");
  const footer = document.querySelector("footer.app-footer");
  const skip = document.querySelector("a.skip-link[href='#main-content']");
  const projectNav = document.querySelector("nav[aria-label='Project switcher']");
  const breadcrumb = document.querySelector("nav[aria-label='Breadcrumb']");
  const tabs = document.querySelector("nav#project-tabs[aria-label='Project views']");
  expect(
    `${label}.landmarks`,
    Boolean(header && main && footer && skip && projectNav && breadcrumb && tabs && main.getAttribute("tabindex") === "-1"),
    [header, main, footer, skip, projectNav, breadcrumb, tabs].map((el) => Boolean(el)).join(",")
  );
}
function checkLabelsAndStructure(label, root) {
  const problems = [];
  for (const element of qsa("[aria-labelledby]", root)) {
    const ids = (element.getAttribute("aria-labelledby") || "").trim().split(/\s+/).filter(Boolean);
    if (ids.length === 0) problems.push(`${describe(element)} empty aria-labelledby`);
    for (const id of ids) {
      const target = document.getElementById(id);
      if (!target || !textOf(target)) problems.push(`${describe(element)} missing #${id}`);
    }
  }
  for (const element of qsa("nav, [role='region']", root)) {
    const name = (element.getAttribute("aria-label") || "").trim() || (element.getAttribute("aria-labelledby") || "").trim();
    if (!name) problems.push(`unlabelled ${describe(element)}`);
  }
  const unlabeled = [];
  for (const element of qsa("a[href], button, summary", root)) {
    if (!visible(element)) continue;
    if (!accessibleName(element)) unlabeled.push(describe(element));
  }
  record(
    `${label}.labelled_controls_and_regions`,
    problems.length === 0 && unlabeled.length === 0,
    [...problems, ...unlabeled.map((item) => `unlabelled ${item}`)].slice(0, 5).join("; ")
  );
}
function checkTargetSizes(label, root) {
  const bad = [];
  let checked = 0;
  for (const element of qsa("a[href], button, summary, [tabindex='0']", root)) {
    if (element.closest && element.closest("[data-role='document-content']")) continue;
    if (!visible(element)) continue;
    const rect = element.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) continue;
    checked += 1;
    if (rect.width < 23.5 || rect.height < 23.5) {
      bad.push(`${describe(element)} ${rect.width.toFixed(1)}x${rect.height.toFixed(1)}`);
    }
  }
  record(
    `${label}.target_sizes_24px`,
    bad.length === 0 && checked > 0,
    checked === 0 ? "no visible controls found" : `checked=${checked}; ${bad.slice(0, 5).join("; ")}`
  );
}
function checkOverflow(label) {
  const doc = document.documentElement;
  const body = document.body;
  const viewRoot = document.getElementById("view-root");
  const overflow = doc.scrollWidth - doc.clientWidth;
  const bodyOverflow = body ? body.scrollWidth - body.clientWidth : 0;
  const viewRect = viewRoot ? viewRoot.getBoundingClientRect() : null;
  const viewOk = !viewRect || viewRect.width <= window.innerWidth + 1;
  record(
    `${label}.reflow_no_horizontal_scroll`,
    overflow <= 1 && bodyOverflow <= 1 && viewOk,
    `innerWidth=${window.innerWidth} docClient=${doc.clientWidth} docScroll=${doc.scrollWidth} bodyScroll=${body ? body.scrollWidth : 0}`
  );
}
function checkAriaCurrent(label, viewKey) {
  const activeTabs = qsa("#project-tabs a[aria-current='page']");
  const activeProjectLinks = qsa("#project-switcher-list a[aria-current='page']");
  const activeBreadcrumb = qsa("#breadcrumb [aria-current='page']");
  if (viewKey === "projects") {
    expect(
      `${label}.aria_current`,
      activeTabs.length === 0 && activeProjectLinks.length === 0 && activeBreadcrumb.length === 1 && /Projects/.test(textOf(activeBreadcrumb[0])),
      `tabs=${activeTabs.length} projects=${activeProjectLinks.length} breadcrumb=${activeBreadcrumb.length}`
    );
    return;
  }
  const tab = activeTabs.find((element) => element.getAttribute("data-view") === viewKey);
  const project = activeProjectLinks.find((element) => element.getAttribute("data-project-id") === PROJECT_ID);
  expect(
    `${label}.aria_current`,
    Boolean(tab) && activeTabs.length === 1 && Boolean(project) && activeBreadcrumb.length >= 1,
    `tabs=${activeTabs.length} tab=${Boolean(tab)} project=${Boolean(project)} breadcrumb=${activeBreadcrumb.length}`
  );
}
function checkFreshnessSurface(label, root) {
  const rows = qsa("[data-freshness-state]", root);
  if (rows.length === 0) {
    record(`${label}.freshness_surface`, false, "no [data-freshness-state] rows present");
    return;
  }
  const problems = [];
  for (const row of rows.slice(0, 80)) {
    const state = row.getAttribute("data-freshness-state");
    const badge = row.querySelector("[role='img'][aria-label]");
    const aria = badge ? badge.getAttribute("aria-label") || "" : "";
    const bodyText = `${textOf(row)} ${aria}`;
    if (!badge || !aria.includes(state)) problems.push(`${state}: missing icon/aria badge`);
    if (!/not proven process liveness|IN_PROGRESS alone never implies ACTIVE/.test(bodyText)) {
      problems.push(`${state}: missing ACTIVE-not-liveness limitation`);
    }
    if (!/Reason:/.test(textOf(row))) problems.push(`${state}: missing reason`);
    if (!/Last evidence:|Summary evaluated at:|No evidence timestamp/.test(textOf(row))) {
      problems.push(`${state}: missing evidence timestamp/label`);
    }
  }
  if (root.querySelector("[data-role='freshness-summary']")) {
    const limitations = qsa("[data-role='freshness-limitation']", root);
    if (limitations.length === 0 || !limitations.every((el) => /not proven process liveness|IN_PROGRESS alone never implies ACTIVE/.test(textOf(el)))) {
      problems.push("missing adjacent freshness-limitation");
    }
  }
  record(`${label}.freshness_surface`, problems.length === 0, `${rows.length} rows; ${problems.slice(0, 5).join("; ")}`);
}

async function navigate(hash, rootRole) {
  const app = window.__dashboardShellApp;
  app.navigate(hash);
  await waitFor(`view ${hash}`, () => {
    const viewRoot = document.getElementById("view-root");
    const root = viewRoot && viewRoot.querySelector(`[data-role='${rootRole}']`);
    return Boolean(root) && (!viewRoot || viewRoot.getAttribute("aria-busy") !== "true");
  });
  await sleep(40);
}

async function checkConnectionStates() {
  const app = window.__dashboardShellApp;
  const status = document.getElementById("connection-status");
  const banner = document.getElementById("connection-banner");
  const bannerText = document.getElementById("connection-banner-text");
  const icon = document.getElementById("connection-icon");
  expect(
    "connection.initial_idle_hidden",
    Boolean(status && banner && bannerText && icon)
      && status.getAttribute("data-connection") === "idle"
      && /Live updates idle/.test(textOf(status))
      && banner.hidden === true
      && textOf(bannerText) === ""
      && icon.getAttribute("aria-hidden") === "true"
      && textOf(icon).length > 0,
    `status=${status ? status.getAttribute("data-connection") : "missing"} hidden=${banner ? banner.hidden : "missing"}`
  );
  const transitions = [
    ["connected", true, false, /Live updates connected/, null],
    ["reconnecting", true, true, /Live updates reconnecting/, /reconnecting/i],
    ["polling", true, true, /Live updates via polling/, /Live stream unavailable; polling for updates automatically\./],
    ["disconnected", true, true, /Live updates disconnected/, /disconnected/i],
    ["idle", true, false, /Live updates idle/, null],
  ];
  for (const [state, known, expectedVisible, labelPattern, messagePattern] of transitions) {
    if (!known) continue;
    app.setConnectionState(state);
    await sleep(20);
    const problems = [];
    if (status.getAttribute("data-connection") !== state) problems.push("status-state");
    if (!labelPattern.test(textOf(status))) problems.push("status-label");
    if (banner.hidden === expectedVisible) problems.push(`banner-hidden=${banner.hidden}`);
    if (state === "connected" && !banner.hidden) problems.push("connected-banner-visible");
    if (expectedVisible) {
      if (!visible(banner)) problems.push("banner-not-visible");
      if (messagePattern && !messagePattern.test(textOf(bannerText))) problems.push("banner-message");
      if (state === "polling" && /stale|Reconnect/i.test(textOf(bannerText))) problems.push("polling-message-overclaims");
      if (state === "disconnected" && !/stale/i.test(textOf(bannerText))) problems.push("disconnected-missing-stale");
    } else if (textOf(bannerText) !== "") {
      problems.push("hidden-banner-has-text");
    }
    record(
      `connection.${state}`,
      problems.length === 0,
      problems.length
        ? problems.join(",")
        : `status=${status.getAttribute("data-connection")} bannerHidden=${banner.hidden} banner="${textOf(bannerText).slice(0, 90)}"`
    );
  }
  app.setConnectionState("idle");
}

async function checkLiveRegion() {
  const app = window.__dashboardShellApp;
  const live = document.getElementById("shell-live-region");
  const attrsOk = Boolean(live)
    && live.getAttribute("role") === "status"
    && live.getAttribute("aria-live") === "polite"
    && live.getAttribute("aria-atomic") === "true"
    && live.classList.contains("visually-hidden");
  record("aria_live.polite_attributes", attrsOk, live ? `role=${live.getAttribute("role")} live=${live.getAttribute("aria-live")} atomic=${live.getAttribute("aria-atomic")}` : "missing");
  const initial = textOf(live);
  record("aria_live.initial_load_suppressed", initial === "", `initial="${initial}"`);
  const currentRevision = app.getState().revision;
  const altRevision = currentRevision && currentRevision.endsWith("a".repeat(64))
    ? `sha256:${"b".repeat(64)}`
    : `sha256:${"a".repeat(64)}`;
  const result = await app.handleStateChanged({
    project_id: PROJECT_ID,
    revision: altRevision,
    changed_domains: ["activity"],
  });
  await waitFor("shell live refresh announcement", () => /Dashboard (?:data )?updated/.test(textOf(live)), 8000).catch(() => null);
  const announced = textOf(live);
  record(
    "aria_live.refresh_announced",
    Boolean(result && result.applied) && /Dashboard (?:data )?updated/.test(announced),
    `applied=${Boolean(result && result.applied)} text="${announced.slice(0, 160)}"`
  );
  record(
    "aria_live.no_dropped_announcements",
    (app.getAnnouncementSnapshot().dropped || 0) === 0,
    JSON.stringify(app.getAnnouncementSnapshot())
  );
}

async function checkSkipLink() {
  const app = window.__dashboardShellApp;
  const skip = document.querySelector("a.skip-link[href='#main-content']");
  const main = document.getElementById("main-content");
  if (!skip || !main) {
    record("skip_link.present", false, "missing skip link or main");
    return;
  }
  const initialHash = location.hash;
  const initialRoute = app.getState().route;
  const initialView = app.getState().currentView;
  try {
    skip.focus({ focusVisible: true });
  } catch (_error) {
    skip.focus();
  }
  await sleep(30);
  const focusedStyle = getComputedStyle(skip);
  const focusMatches = skip.matches(":focus");
  const focusVisible = skip.matches(":focus-visible");
  const rect = skip.getBoundingClientRect();
  record(
    "focus_visible.skip_link",
    focusVisible && focusMatches && focusedStyle.outlineStyle !== "none" && parseFloat(focusedStyle.outlineWidth || "0") >= 2,
    `active=${document.activeElement === skip} focus=${focusMatches} fv=${focusVisible} outline=${focusedStyle.outlineStyle}/${focusedStyle.outlineWidth}`
  );
  record("skip_link.keyboard_reachable_and_visible_on_focus", rect.top >= -1 && rect.height >= 24, `top=${rect.top.toFixed(1)} h=${rect.height.toFixed(1)} transform=${focusedStyle.transform}`);
  skip.click();
  await sleep(80);
  record("skip_link.focuses_main", document.activeElement === main || (document.activeElement && main.contains(document.activeElement)), `active=${describe(document.activeElement)}`);
  record(
    "skip_link.preserves_route",
    location.hash === initialHash
      && app.getState().route
      && app.getState().route.ok === true
      && app.getState().route.hash === initialRoute.hash
      && app.getState().currentView === initialView
      && !textOf(document.getElementById("view-root")).includes("Unknown route"),
    `hash=${location.hash} route=${app.getState().route && app.getState().route.hash}`
  );
  location.hash = "#main-content";
  await sleep(150);
  record(
    "skip_link.fragment_hash_ignored",
    app.getState().route && app.getState().route.ok === true
      && app.getState().route.hash === initialRoute.hash
      && app.getState().currentView === initialView
      && !textOf(document.getElementById("view-root")).includes("Unknown route"),
    `hash=${location.hash} route=${app.getState().route && app.getState().route.hash}`
  );
  location.hash = "#section-note";
  await sleep(150);
  record(
    "skip_link.markdown_fragment_hash_ignored",
    app.getState().route && app.getState().route.ok === true
      && app.getState().route.hash === initialRoute.hash
      && !textOf(document.getElementById("view-root")).includes("Unknown route"),
    `hash=${location.hash} route=${app.getState().route && app.getState().route.hash}`
  );
  app.navigate(initialHash);
  await waitFor("restore route after fragment checks", () => app.getState().route && app.getState().route.ok === true, 8000).catch(() => null);
  await sleep(60);
}

function checkContrast(label) {
  const samples = [];
  const addSample = (element, name) => {
    if (!element || !visible(element)) return;
    const style = getComputedStyle(element);
    const fg = parseColor(style.color);
    const bg = effectiveBackground(element);
    if (!fg || !bg) return;
    samples.push({ name, ratio: contrastRatio(fg, bg), fg: style.color, bg: `rgb(${Math.round(bg.r)}, ${Math.round(bg.g)}, ${Math.round(bg.b)})` });
  };
  addSample(document.body, "body");
  addSample(document.querySelector(".eyebrow"), "eyebrow");
  addSample(document.querySelector(".limitation-note"), "limitation-note");
  addSample(document.querySelector(".project-link"), "project-link");
  addSample(document.querySelector(".tab-link[aria-current='page']"), "active-tab");
  addSample(document.querySelector(".badge-readonly"), "readonly-badge");
  addSample(document.querySelector(".badge-localhost"), "localhost-badge");
  for (const item of qsa(".legend-item")) {
    addSample(item, `legend:${item.getAttribute("data-legend-group")}:${item.getAttribute("data-legend-key")}`);
    const desc = item.querySelector(".legend-desc");
    if (desc) addSample(desc, `legend-desc:${item.getAttribute("data-legend-key")}`);
  }
  for (const badge of qsa(".status-badge").slice(0, 40)) {
    addSample(badge, `status:${badge.getAttribute("data-status") || badge.textContent.trim().slice(0, 20)}`);
  }
  for (const button of qsa("button").slice(0, 15)) {
    addSample(button, `button:${textOf(button).slice(0, 24)}`);
  }
  const failures = samples.filter((sample) => sample.ratio < 4.5);
  const minimum = samples.reduce((min, sample) => Math.min(min, sample.ratio), 99);
  record(
    `${label}.contrast_text_aa`,
    samples.length >= 15 && failures.length === 0,
    `samples=${samples.length} min=${minimum.toFixed(2)} failures=${failures.slice(0, 5).map((item) => `${item.name}:${item.ratio.toFixed(2)}`).join("; ")}`
  );
  const focusToken = getComputedStyle(document.documentElement).getPropertyValue("--color-focus").trim();
  const focusColor = parseColor(focusToken);
  if (focusColor) {
    const surfaces = ["--color-bg", "--color-surface", "--color-surface-alt"]
      .map((name) => parseColor(getComputedStyle(document.documentElement).getPropertyValue(name).trim()))
      .filter(Boolean);
    const ratios = surfaces.map((surface) => contrastRatio(focusColor, surface));
    record(
      `${label}.contrast_focus_non_text`,
      ratios.length > 0 && ratios.every((ratio) => ratio >= 3.0),
      `focus ratios=${ratios.map((r) => r.toFixed(2)).join(",")}`
    );
  } else {
    record(`${label}.contrast_focus_non_text`, false, `unparsed focus token ${focusToken}`);
  }
}

function checkResourcesSameOrigin() {
  const resources = performance.getEntriesByType("resource").map((entry) => entry.name);
  const foreign = resources.filter((url) => {
    try {
      const parsed = new URL(url, location.href);
      return parsed.origin !== location.origin;
    } catch (_error) {
      return true;
    }
  });
  record(
    "resources.same_origin",
    foreign.length === 0 && resources.length > 0,
    `count=${resources.length} foreign=${foreign.slice(0, 3).join(",")}`
  );
  const externalElements = qsa("script[src], link[href], img[src]").filter((el) => {
    try {
      const url = new URL(el.getAttribute("src") || el.getAttribute("href"), location.href);
      return url.origin !== location.origin;
    } catch (_error) {
      return true;
    }
  });
  record("resources.no_external_elements", externalElements.length === 0, externalElements.map(describe).join(","));
}

const VIEW_CHECKS = [
  {
    key: "overview",
    hash: `#/projects/${PROJECT_ID}/overview`,
    root: "project-view",
    limitations: ["not provider-side attestation", "not proven process liveness", "orchestration/orchctl.py"],
    freshness: true,
  },
  {
    key: "projects",
    hash: "#/projects",
    root: "projects-view",
    limitations: ["without spawning orchctl validate", "not proven process liveness"],
    freshness: true,
  },
  {
    key: "health",
    hash: `#/projects/${PROJECT_ID}/health`,
    root: "health-view",
    limitations: ["not provider-side attestation", "not proven process liveness", "orchestration/orchctl.py"],
    freshness: true,
  },
  {
    key: "model-lock",
    hash: `#/projects/${PROJECT_ID}/model-lock`,
    root: "model-lock-view",
    limitations: ["not provider-side attestation"],
    freshness: false,
  },
  {
    key: "agents",
    hash: `#/projects/${PROJECT_ID}/agents`,
    root: "agents-view",
    limitations: ["not provider-side attestation", "not proven process liveness"],
    freshness: true,
  },
  {
    key: "delegations",
    hash: `#/projects/${PROJECT_ID}/delegations`,
    root: "delegations-view",
    limitations: ["protocol-recorded evidence"],
    freshness: false,
  },
  {
    key: "activity",
    hash: `#/projects/${PROJECT_ID}/activity`,
    root: "activity-view",
    limitations: ["not a second event store"],
    freshness: false,
  },
  {
    key: "documents",
    hash: `#/projects/${PROJECT_ID}/documents`,
    root: "documents-view",
    limitations: ["Derived Markdown view generated by orchctl", "canonical state.json and structured endpoints remain authoritative"],
    freshness: false,
  },
];

async function checkDocumentsReader() {
  const select = document.querySelector("[data-role='select-document'][data-doc-id='IDEA.md']")
    || document.querySelector("[data-role='select-document']");
  record("documents.select_control_present", Boolean(select), select ? select.getAttribute("data-doc-id") || "first" : "none");
  if (!select) return;
  select.click();
  await waitFor("document reader", () => document.querySelector("[data-role='document-reader'] [data-role='document-content']"), 20000);
  await sleep(50);
  const reader = document.querySelector("[data-role='document-reader']");
  const content = reader ? reader.querySelector("[data-role='document-content']") : null;
  const readerHeadings = reader ? qsa("h1,h2,h3,h4,h5,h6", reader).map((h) => ({ level: Number(h.tagName.slice(1)), text: textOf(h), id: h.id })) : [];
  const readerProblems = [];
  if (!reader || !content) readerProblems.push("missing reader/content");
  if (readerHeadings.length === 0) readerProblems.push("no reader headings");
  if (readerHeadings.length && readerHeadings[0].level !== 4) readerProblems.push(`first reader heading h${readerHeadings[0].level}`);
  for (const heading of readerHeadings) if (heading.level < 4) readerProblems.push(`reader heading h${heading.level}`);
  for (let index = 1; index < readerHeadings.length; index += 1) {
    const diff = readerHeadings[index].level - readerHeadings[index - 1].level;
    if (diff < 0 || diff > 1) readerProblems.push(`reader heading jump h${readerHeadings[index - 1].level}->h${readerHeadings[index].level}`);
  }
  record("documents.reader_heading_hierarchy", readerProblems.length === 0, readerProblems.slice(0, 5).join("; ") || readerHeadings.map((h) => `h${h.level}`).join(","));
  const contentHeadings = content ? qsa("h1,h2,h3,h4,h5,h6", content).map((h) => Number(h.tagName.slice(1))) : [];
  const contentProblems = [];
  if (contentHeadings.length === 0) contentProblems.push("no Markdown headings rendered");
  if (contentHeadings.some((level) => level < 4 || level > 6)) contentProblems.push(`content levels out of range ${contentHeadings.join(",")}`);
  for (let index = 1; index < contentHeadings.length; index += 1) {
    if (contentHeadings[index] < contentHeadings[index - 1] || contentHeadings[index] - contentHeadings[index - 1] > 1) {
      contentProblems.push(`content heading jump ${contentHeadings[index - 1]}->${contentHeadings[index]}`);
    }
  }
  record("documents.content_heading_monotonic", contentProblems.length === 0, contentProblems.slice(0, 5).join("; ") || contentHeadings.map((level) => `h${level}`).join(","));
  const label = reader ? reader.querySelector("[data-role='document-content-label']") : null;
  record(
    "documents.content_label_non_heading",
    Boolean(label) && tagOf(label) === "p" && /Document content/.test(textOf(label)),
    label ? `${tagOf(label)}:${textOf(label)}` : "missing"
  );
  const labelledby = content ? content.getAttribute("aria-labelledby") : "";
  const headingTarget = labelledby ? document.getElementById(labelledby) : null;
  record(
    "documents.content_region_labelled",
    Boolean(content) && content.getAttribute("role") === "region"
      && Boolean(headingTarget) && headingTarget.tagName.toLowerCase() === "h4"
      && content.getAttribute("tabindex") === "0",
    `role=${content ? content.getAttribute("role") : "missing"} labelledby=${labelledby} target=${headingTarget ? tagOf(headingTarget) : "missing"}`
  );
  const readerText = textOf(reader);
  record(
    "documents.reader_derived_limitation",
    /canonical state\.json and structured endpoints remain authoritative/.test(readerText)
      && /Project revision:/.test(readerText),
    `revisionText=${/Project revision:/.test(readerText)} derived=${/canonical state\.json/.test(readerText)}`
  );
  const unsafeChildren = reader ? qsa("script, iframe, object, embed, img, link", reader) : [];
  record("documents.reader_no_external_or_active_elements", unsafeChildren.length === 0, unsafeChildren.map(describe).join(","));
  checkHeadingOutline("documents.reader_document", document, { allowH1: true, expectSingleH1: true, firstLevel: 1 });
  checkTargetSizes("documents.reader", document);
  checkOverflow("documents.reader");
}

async function run() {
  try {
    await waitFor("shell app boot", () => globalThis.__dashboardShellApp && globalThis.__dashboardShellApp.getState().started, 25000);
    const app = globalThis.__dashboardShellApp;
    await waitFor("initial project view", () => document.querySelector("#view-root [data-role='project-view']"), 25000);
    await sleep(80);
    record("browser.mode", true, `${mode} innerWidth=${window.innerWidth} innerHeight=${window.innerHeight} dpr=${window.devicePixelRatio}`);
    checkLandmarks("shell");
    checkHeadingOutline("document", document, { allowH1: true, expectSingleH1: true, firstLevel: 1 });
    checkLabelsAndStructure("shell", document);
    checkTargetSizes("shell", document);
    checkOverflow("shell");
    checkResourcesSameOrigin();
    await checkLiveRegion();
    await checkSkipLink();
    await checkConnectionStates();

    for (const spec of VIEW_CHECKS) {
      await navigate(spec.hash, spec.root);
      const root = document.querySelector(`[data-role='${spec.root}']`);
      record(`view.${spec.key}.mounted`, Boolean(root), root ? describe(root) : "missing");
      if (!root) continue;
      expect(
        `view.${spec.key}.aria_labelledby`,
        Boolean(root.getAttribute("aria-labelledby")) && Boolean(document.getElementById(root.getAttribute("aria-labelledby"))),
        root.getAttribute("aria-labelledby") || "missing"
      );
      checkLandmarks(`view.${spec.key}`);
      checkHeadingOutline(`view.${spec.key}`, root, { firstLevel: 2 });
      checkHeadingOutline(`document.${spec.key}`, document, { allowH1: true, expectSingleH1: true, firstLevel: 1 });
      checkLabelsAndStructure(`view.${spec.key}`, root);
      checkAriaCurrent(`view.${spec.key}`, spec.key);
      checkTargetSizes(`view.${spec.key}`, document);
      checkOverflow(`view.${spec.key}`);
      const viewText = textOf(root);
      const missingLimits = spec.limitations.filter((phrase) => !viewText.includes(phrase));
      record(`view.${spec.key}.contextual_limitations`, missingLimits.length === 0, `missing=${missingLimits.join(" | ")}`);
      if (spec.freshness) checkFreshnessSurface(`view.${spec.key}`, root);
      if (spec.key === "activity") {
        record(
          "activity.no_duplicate_connection_banner",
          qsa("[data-role='activity-connection-banner']").length === 0,
          "shell owns connection banner"
        );
        record(
          "activity.no_duplicate_live_region",
          qsa("[data-role='activity-live-region']").length === 0,
          "shell owns polite live region in shell mode"
        );
      }
      if (spec.key === "overview" || spec.key === "health" || spec.key === "documents") {
        const actionButton = root.querySelector("button.va-retry, button.vc-control, button.vb-action");
        if (actionButton) {
          try {
            actionButton.focus({ focusVisible: true });
          } catch (_error) {
            actionButton.focus();
          }
          await sleep(20);
          const style = getComputedStyle(actionButton);
          record(
            `focus_visible.${spec.key}_button`,
            actionButton.matches(":focus-visible") && style.outlineStyle !== "none" && parseFloat(style.outlineWidth || "0") >= 2,
            `button="${textOf(actionButton).slice(0, 40)}" active=${document.activeElement === actionButton} fv=${actionButton.matches(":focus-visible")} outline=${style.outlineStyle}/${style.outlineWidth}`
          );
        }
      }
      if (spec.key === "documents") {
        await checkDocumentsReader();
      }
    }
    checkContrast("contrast");
  } catch (error) {
    record("harness.runtime_error", false, error && error.stack ? error.stack : String(error));
  } finally {
    if (!finished) {
      finished = true;
      const failures = results.filter((item) => item.status === "FAIL");
      const summary = {
        ok: failures.length === 0,
        mode,
        pass: results.filter((item) => item.status === "PASS").length,
        fail: failures.length,
        results,
        viewport: {
          innerWidth: window.innerWidth,
          innerHeight: window.innerHeight,
          clientWidth: document.documentElement.clientWidth,
          devicePixelRatio: window.devicePixelRatio,
          userAgent: navigator.userAgent,
        },
      };
      globalThis.__phase2A11yResult = summary;
      try {
        const pre = document.createElement("pre");
        pre.id = "phase2-a11y-result";
        pre.textContent = JSON.stringify(summary);
        document.body.appendChild(pre);
        document.documentElement.setAttribute("data-phase2-a11y-done", "true");
      } catch (_error) {
        // The CDP result object is authoritative even if DOM insertion fails.
      }
    }
  }
}

void run();
"""


def _browser_modes() -> list[dict[str, Any]]:
    return [
        {"name": "desktop1280", "width": 1280, "height": 900, "scale": 1.0, "expected_inner": 1280},
        {"name": "zoom200_640", "width": 640, "height": 450, "scale": 2.0, "expected_inner": 640},
        {"name": "reflow320", "width": 320, "height": 800, "scale": 1.0, "expected_inner": 320},
    ]


def _run_chromium_harness() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Run served-shell browser checks via Chromium CDP; return results + metadata."""
    from dashboard.config import DashboardConfig
    from dashboard.http import create_server
    from dashboard.tests import fixtures

    results: list[dict[str, Any]] = []
    metadata: dict[str, Any] = {"browser": "chromium", "harness": "phase2-a11y-harness", "modes": []}
    chromium = shutil.which("chromium")
    if not chromium:
        return results, metadata

    with tempfile.TemporaryDirectory(prefix="dashboard-phase2-a11y-") as tmp:
        tmp_path = Path(tmp)
        fixture_root = tmp_path / "repo"
        fixture_root.mkdir()
        fixtures.build_healthy_root(fixture_root)
        static_copy = fixture_root / "dashboard" / "static"
        shutil.copytree(STATIC_ROOT, static_copy)
        harness_js = HARNESS_JS_TEMPLATE.replace("__PROJECT_ID__", json.dumps(PROJECT_ID))
        (static_copy / "js" / "__phase2_a11y_harness__.mjs").write_text(harness_js, encoding="utf-8")
        index_path = static_copy / "index.html"
        index_text = index_path.read_text(encoding="utf-8")
        injection = '<script type="module" src="/static/js/__phase2_a11y_harness__.mjs"></script>\n</body>'
        if "</body>" not in index_text:
            raise RuntimeError("static index.html missing </body>")
        index_path.write_text(index_text.replace("</body>", injection, 1), encoding="utf-8")

        server = create_server(
            DashboardConfig(data_root=fixture_root, static_root=static_copy, port=0, host="127.0.0.1"),
            log_stream=io.StringIO(),
        )
        serve_thread = threading.Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.05},
            name="phase2-a11y-dashboard-server",
            daemon=True,
        )
        serve_thread.start()
        base_url = server.loopback_url
        try:
            for mode in _browser_modes():
                profile = tmp_path / f"profile-{mode['name']}"
                profile.mkdir()
                log_path = tmp_path / f"chromium-{mode['name']}.log"
                env = _child_process_env(home=str(tmp_path))
                with log_path.open("w", encoding="utf-8") as log_handle:
                    proc = subprocess.Popen(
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
                ws: MinimalWebSocket | None = None
                try:
                    port_file = profile / "DevToolsActivePort"
                    deadline = time.time() + 15
                    while time.time() < deadline and not port_file.exists():
                        if proc.poll() is not None:
                            break
                        time.sleep(0.05)
                    if not port_file.exists():
                        raise RuntimeError(
                            f"chromium did not expose DevTools port: {(log_path.read_text(encoding='utf-8', errors='replace'))[:400]}"
                        )
                    devtools_port = int(port_file.read_text(encoding="utf-8").splitlines()[0])
                    connection = http.client.HTTPConnection("127.0.0.1", devtools_port, timeout=10)
                    connection.request("GET", "/json/list")
                    response = connection.getresponse()
                    targets = json.loads(response.read().decode("utf-8"))
                    connection.close()
                    page_target = next(
                        (target for target in targets if target.get("type") == "page"),
                        None,
                    )
                    if not page_target or not page_target.get("webSocketDebuggerUrl"):
                        raise RuntimeError(f"no page target: {targets}")
                    ws = MinimalWebSocket(page_target["webSocketDebuggerUrl"])
                    cdp = CDPClient(ws)
                    cdp.call("Page.enable")
                    cdp.call("Runtime.enable")
                    try:
                        cdp.call("Emulation.setFocusEmulationEnabled", {"enabled": True})
                    except Exception:
                        pass
                    try:
                        cdp.call("Page.bringToFront")
                    except Exception:
                        pass
                    cdp.call(
                        "Emulation.setDeviceMetricsOverride",
                        {
                            "width": mode["width"],
                            "height": mode["height"],
                            "deviceScaleFactor": mode["scale"],
                            "mobile": False,
                        },
                    )
                    url = base_url + f"/#/projects/{PROJECT_ID}/overview"
                    cdp.call("Page.navigate", {"url": url})
                    result: dict[str, Any] | None = None
                    deadline = time.time() + 60
                    while time.time() < deadline:
                        evaluation = cdp.call(
                            "Runtime.evaluate",
                            {
                                "expression": "(() => { const v = globalThis.__phase2A11yResult; return v ? JSON.stringify(v) : null; })()",
                                "returnByValue": True,
                            },
                            timeout=15,
                        )
                        value = evaluation.get("result", {}).get("value")
                        if isinstance(value, str) and value:
                            result = json.loads(value)
                            break
                        if proc.poll() is not None:
                            break
                        time.sleep(0.1)
                    if result is None:
                        snippet = ""
                        try:
                            debug_eval = cdp.call(
                                "Runtime.evaluate",
                                {
                                    "expression": "document.body ? document.body.innerText.slice(0, 800) : '<no body>'",
                                    "returnByValue": True,
                                },
                                timeout=5,
                            )
                            snippet = str(debug_eval.get("result", {}).get("value") or "")
                        except Exception:
                            snippet = ""
                        raise RuntimeError(
                            f"harness result timeout (mode={mode['name']}, log={(log_path.read_text(encoding='utf-8', errors='replace'))[:300]!r}, body={snippet!r})"
                        )
                    viewport = result.get("viewport", {})
                    results.append(
                        {
                            "name": f"browser.{mode['name']}.viewport",
                            "ok": int(viewport.get("innerWidth", -1)) == mode["expected_inner"]
                            and abs(float(viewport.get("devicePixelRatio", 0)) - mode["scale"]) < 0.01,
                            "detail": f"expected={mode['expected_inner']}x{mode['height']}@{mode['scale']} got={viewport}",
                        }
                    )
                    for item in result.get("results", []):
                        results.append(
                            {
                                "name": f"browser.{mode['name']}.{item.get('name', 'check')}",
                                "ok": item.get("status") == "PASS",
                                "detail": item.get("detail", ""),
                            }
                        )
                    if mode["name"] == "desktop1280":
                        keyboard_results = _keyboard_walkthrough(cdp)
                        results.extend(keyboard_results)
                        metadata["keyboard_checks"] = len(keyboard_results)
                    metadata["modes"].append(
                        {
                            "name": mode["name"],
                            "width": mode["width"],
                            "height": mode["height"],
                            "scale": mode["scale"],
                            "viewport": viewport,
                            "pass": result.get("pass", 0),
                            "fail": result.get("fail", 0),
                            "ok": result.get("ok", False),
                        }
                    )
                finally:
                    if ws is not None:
                        ws.close()
                    if proc.poll() is None:
                        proc.terminate()
                        try:
                            proc.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                            proc.wait(timeout=5)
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
    return results, metadata


def _run_browser_checks(c: CheckCollector) -> None:
    preflight = _preflight_report()
    browser_name = shutil.which("chromium")
    if not preflight.get("browser", {}).get("available_any") or not browser_name:
        c.skip(
            "browser.served_shell_chromium",
            "No preinstalled headless browser detected by preflight; served-shell checks recorded as tooling limitation.",
        )
        return
    try:
        results, metadata = _run_chromium_harness()
    except Exception as exc:  # noqa: BLE001 - surfaced as explicit check failure
        c.check("browser.served_shell_chromium", False, f"{type(exc).__name__}: {exc}")
        return
    if not results:
        c.check("browser.served_shell_chromium", False, "No browser checks executed")
        return
    failed_checks = 0
    for item in results:
        name = item["name"]
        detail = item.get("detail", "")
        c.check(name, item["ok"], detail)
        if not item["ok"]:
            failed_checks += 1
    modes = metadata.get("modes", [])
    c.check(
        "browser.served_shell_summary",
        bool(modes)
        and failed_checks == 0
        and all(mode.get("fail", 0) == 0 for mode in modes),
        json.dumps(
            [
                {
                    "name": mode["name"],
                    "viewport": f"{mode['width']}x{mode['height']}@{mode['scale']}",
                    "pass": mode["pass"],
                    "fail": mode["fail"],
                }
                for mode in modes
            ],
            sort_keys=True,
        ),
    )


# --------------------------------------------------------------------------- run all checks


def run_all_checks(*, verbose: bool = False) -> CheckCollector:
    collector = CheckCollector()
    categories = [
        ("files", _check_files),
        ("shell", _check_shell_html),
        ("legend", _check_shell_legend),
        ("assets", _check_no_inline_or_external),
        ("css", _check_css),
        ("contrast", _check_contrast),
        ("shell_contracts", _check_shell_script_contracts),
        ("views", _check_views_static),
        ("mutation", _check_mutation_boundary),
        ("freshness", _check_freshness_and_limitations),
        ("documents_focus", _check_documents_and_focus),
        ("cases", _check_cases_regression),
        ("preflight", _check_preflight),
    ]
    for name, function in categories:
        try:
            function(collector)
        except Exception as exc:  # noqa: BLE001
            collector.check(f"{name}.internal_error", False, f"{type(exc).__name__}: {exc}")
    _run_node_wrappers(collector)
    _run_browser_checks(collector)
    return collector


HIGHLIGHT_PREFIXES = (
    "preflight.",
    "node.",
    "contrast.",
    "css.target_size",
    "css.focus_visible",
    "css.reduced_motion",
    "css.target_min",
    "css.reflow",
    "views.phase2_structure",
    "mutation.no_unsafe_sinks",
    "browser.served_shell",
    "browser.desktop1280.keyboard.",
)
HIGHLIGHT_SUFFIXES = (
    ".viewport",
    ".contrast_text_aa",
    ".contrast_focus_non_text",
    ".focus_visible.skip_link",
    ".focus_visible.overview_button",
    ".focus_visible.health_button",
    ".focus_visible.documents_button",
    ".skip_link.focuses_main",
    ".skip_link.preserves_route",
    ".skip_link.fragment_hash_ignored",
    ".skip_link.markdown_fragment_hash_ignored",
    ".skip_link.keyboard_reachable_and_visible_on_focus",
    ".aria_live.polite_attributes",
    ".aria_live.initial_load_suppressed",
    ".aria_live.refresh_announced",
    ".aria_live.no_dropped_announcements",
    ".connection.initial_idle_hidden",
    ".connection.connected",
    ".connection.reconnecting",
    ".connection.polling",
    ".connection.disconnected",
    ".documents.reader_heading_hierarchy",
    ".documents.content_heading_monotonic",
    ".documents.content_label_non_heading",
    ".documents.content_region_labelled",
    ".documents.reader_derived_limitation",
    ".freshness_surface",
    ".reflow_no_horizontal_scroll",
    ".resources.same_origin",
    ".target_sizes_24px",
    ".aria_current",
)


def _print_evidence_highlights(collector: CheckCollector) -> None:
    print("Selected evidence details:")
    for result in collector.results:
        name = result["name"]
        if result["status"] == "FAIL":
            continue
        if name.startswith(HIGHLIGHT_PREFIXES) or name.endswith(HIGHLIGHT_SUFFIXES):
            print(f"  [{result['status']}] {name}: {result['detail']}")


class Phase2AccessibilityChecks(unittest.TestCase):
    """Executable Phase 2 accessibility checks for T-022B."""

    maxDiff = None
    collector: CheckCollector | None = None

    @classmethod
    def setUpClass(cls) -> None:
        cls.collector = run_all_checks(verbose=False)

    @classmethod
    def tearDownClass(cls) -> None:
        collector = cls.collector
        if collector is not None:
            for line in collector.summary_lines(verbose=False):
                print(line)
            _print_evidence_highlights(collector)

    def _assert_category(self, fragment: str) -> None:
        assert self.collector is not None
        selected = [result for result in self.collector.results if fragment in result["name"]]
        self.assertTrue(selected, f"no checks matched {fragment!r}")
        failures = [
            result for result in selected if result["status"] in ("FAIL", "GAP")
        ]
        self.assertFalse(
            failures,
            "\n".join(
                f"{item['status']} {item['name']}: {item['detail']}" for item in failures
            ),
        )

    def test_00_no_failures_or_gaps(self) -> None:
        assert self.collector is not None
        problems = [
            result
            for result in self.collector.results
            if result["status"] in ("FAIL", "GAP")
        ]
        self.assertTrue(self.collector.ok)
        self.assertFalse(
            problems,
            "\n".join(
                f"{item['status']} {item['name']}: {item['detail']}" for item in problems
            ),
        )

    def test_01_static_shell_and_assets(self) -> None:
        for fragment in (
            "files.",
            "shell.",
            "legend.",
            "assets.",
            "cases.",
            "views.",
            "mutation.",
        ):
            self._assert_category(fragment)

    def test_02_css_and_contrast(self) -> None:
        for fragment in ("css.", "contrast."):
            self._assert_category(fragment)

    def test_03_freshness_limitations_and_documents(self) -> None:
        for fragment in ("freshness.", "limitations.", "documents.", "focus."):
            self._assert_category(fragment)

    def test_04_preflight_q001_q002(self) -> None:
        self._assert_category("preflight.")

    def test_05_node_wrappers_executed(self) -> None:
        assert self.collector is not None
        selected = [result for result in self.collector.results if result["name"].startswith("node.")]
        self.assertTrue(selected)
        failures = [result for result in selected if result["status"] == "FAIL"]
        self.assertFalse(failures, "\n".join(f"{r['name']}: {r['detail']}" for r in failures))

    def test_06_served_shell_browser_checks(self) -> None:
        assert self.collector is not None
        selected = [result for result in self.collector.results if result["name"].startswith("browser.")]
        self.assertTrue(selected)
        failures = [
            result for result in selected if result["status"] in ("FAIL", "GAP")
        ]
        self.assertFalse(
            failures,
            "\n".join(
                f"{result['status']} {result['name']}: {result['detail']}"
                for result in failures
            ),
        )

    def test_07_bytecode_cleanup_is_process_scoped_and_mtime_gated(self) -> None:
        class FakeModule:
            __file__ = ""

        with tempfile.TemporaryDirectory(prefix="a11y-pyc-cleanup-") as tmp:
            dashboard_dir = Path(tmp) / "dashboard"
            source_dir = dashboard_dir / "tests"
            source_dir.mkdir(parents=True)
            source = source_dir / "demo_module.py"
            source.write_text("# demo\n", encoding="utf-8")
            pycache = source_dir / "__pycache__"
            pycache.mkdir()
            cache = Path(importlib.util.cache_from_source(str(source)))
            cache.write_bytes(b"stale")
            now_ns = time.time_ns()
            old_ns = now_ns - 10_000_000_000
            os.utime(cache, ns=(old_ns, old_ns))
            fake_module = FakeModule()
            fake_module.__file__ = str(source)
            process_start_ns = now_ns - 5_000_000_000
            _remove_generated_bytecode_for(
                [fake_module],
                dashboard_dir=dashboard_dir,
                process_start_ns=process_start_ns,
            )
            self.assertTrue(
                cache.is_file(), "pre-existing bytecode must survive cleanup"
            )
            self.assertTrue(pycache.is_dir())
            fresh_ns = time.time_ns()
            os.utime(cache, ns=(fresh_ns, fresh_ns))
            self.assertGreater(fresh_ns, process_start_ns)
            _remove_generated_bytecode_for(
                [fake_module],
                dashboard_dir=dashboard_dir,
                process_start_ns=process_start_ns,
            )
            self.assertFalse(cache.exists(), "process-created bytecode must be removed")
            self.assertFalse(
                pycache.exists(), "empty __pycache__ directory must be removed"
            )


def main() -> int:
    collector = run_all_checks(verbose=True)
    for line in collector.summary_lines(verbose=False):
        print(line)
    return 0 if collector.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
