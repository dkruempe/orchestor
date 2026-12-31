#!/usr/bin/env python3
"""Read-only environment preflight probe for dashboard tests and Q-001..Q-006.

Prints a deterministic JSON report describing Python/Node availability,
preinstalled headless browser and accessibility tooling, and recorded evidence
for discovery questions Q-001..Q-006.  The probe never installs packages,
never uses the network and never writes files.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
SCALE_FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "scale-300.json"
BROWSER_CANDIDATES = (
    "chromium",
    "chromium-browser",
    "google-chrome",
    "google-chrome-stable",
    "firefox",
    "firefox-esr",
)
A11Y_BINARY_CANDIDATES = ("axe", "pa11y")
A11Y_PYTHON_MODULES = ("playwright", "axe_selenium_python")


def _run_version(command: list[str], *, timeout: float = 2.0) -> str | None:
    try:
        completed = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout,
            check=False,
            shell=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    lines = [line.strip() for line in completed.stdout.splitlines() if line.strip()]
    return lines[0] if lines else None


def _probe_executable(name: str) -> dict[str, Any]:
    path = shutil.which(name)
    if not path:
        return {"available": False, "command": name, "version": None}
    return {"available": True, "command": name, "version": _run_version([path, "--version"])}


def _module_available(module_name: str) -> bool:
    try:
        return importlib.util.find_spec(module_name) is not None
    except (ImportError, ValueError, AttributeError):
        return False


def _node_probe() -> dict[str, Any]:
    probe = _probe_executable("node")
    version = probe.get("version")
    major = None
    if isinstance(version, str):
        match = re.search(r"(\d+)", version)
        if match:
            major = int(match.group(1))
    return {
        "available": bool(probe["available"]),
        "command": "node",
        "version": version,
        "major": major,
        "test_runner_available": bool(probe["available"] and major is not None and major >= 20),
    }


def _browser_probe() -> dict[str, Any]:
    candidates = {name: _probe_executable(name) for name in BROWSER_CANDIDATES}
    found = sorted(name for name, info in candidates.items() if info["available"])
    return {
        "candidates": candidates,
        "found": found,
        "available_any": bool(found),
        "headless_hint": "Use preinstalled browser for scripted checks when present; otherwise use restricted browser harness/manual evidence.",
    }


def _a11y_probe() -> dict[str, Any]:
    binaries = {name: _probe_executable(name) for name in A11Y_BINARY_CANDIDATES}
    modules = {name: _module_available(name) for name in A11Y_PYTHON_MODULES}
    found_binaries = sorted(name for name, info in binaries.items() if info["available"])
    found_modules = sorted(name for name, available in modules.items() if available)
    return {
        "binaries": binaries,
        "python_modules": modules,
        "found": found_binaries + found_modules,
        "available_any": bool(found_binaries or found_modules),
    }


def _scale_fixture_evidence() -> dict[str, Any]:
    evidence: dict[str, Any] = {
        "path": "dashboard/tests/fixtures/scale-300.json",
        "exists": SCALE_FIXTURE_PATH.is_file(),
        "read_only": True,
    }
    if not SCALE_FIXTURE_PATH.is_file():
        return evidence
    try:
        document = json.loads(SCALE_FIXTURE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        evidence["readable"] = False
        return evidence
    counts = document.get("counts", {}) if isinstance(document, dict) else {}
    evidence.update(
        {
            "readable": True,
            "fixture": document.get("fixture") if isinstance(document, dict) else None,
            "tasks": counts.get("tasks"),
            "waves": counts.get("waves"),
            "events": counts.get("events"),
            "nodes": len(document.get("nodes", [])) if isinstance(document, dict) else None,
        }
    )
    return evidence


def collect_preflight() -> dict[str, Any]:
    """Collect the read-only preflight report (no installs, network or writes)."""
    node = _node_probe()
    browser = _browser_probe()
    a11y = _a11y_probe()
    python_info = {
        "available": True,
        "implementation": platform.python_implementation(),
        "version": platform.python_version(),
        "stdlib_only_runtime": True,
    }
    fixture_evidence = _scale_fixture_evidence()
    questions = {
        "Q-001": {
            "question": "Is Node.js available for running frontend pure-logic tests with the built-in node:test runner, and what version?",
            "status": "ANSWERED",
            "evidence": {
                "node_available": node["available"],
                "node_version": node["version"],
                "node_major": node["major"],
                "node_test_runner_available": node["test_runner_available"],
            },
            "resolution": (
                "Run pure-logic cases via node --test when Node >=20 is available; otherwise use the zero-dependency restricted browser harness without installing packages."
                if node["test_runner_available"]
                else "Node 20+ not detected; do not install packages; use the zero-dependency restricted browser harness and record the automation limitation."
            ),
        },
        "Q-002": {
            "question": "Are headless browser or accessibility-scanning tools (Chromium, Playwright, axe-core) pre-installed without adding dependencies?",
            "status": "ANSWERED",
            "evidence": {
                "browser_found": browser["found"],
                "headless_browser_available": browser["available_any"],
                "a11y_found": a11y["found"],
                "a11y_tool_available": a11y["available_any"],
                "playwright_python_module": a11y["python_modules"].get("playwright", False),
            },
            "resolution": (
                "Use preinstalled browser/a11y tooling where available and record command evidence; never install packages."
                if browser["available_any"] and a11y["available_any"]
                else "Not all browser/a11y tools detected; do not install packages; perform documented manual WCAG 2.2 AA checklist, keyboard walkthrough, reflow and harness evidence, and record the limitation."
            ),
        },
        "Q-003": {
            "question": "Should the dashboard query the live OpenCode session API to verify session liveness, beyond evidence-age freshness?",
            "status": "DEFERRED_OUT_OF_SCOPE",
            "evidence": {
                "freshness_thresholds": {"active_ttl_seconds": 120, "stale_ttl_seconds": 600},
                "evidence_sources": [
                    "state.updated_at",
                    "task.started_at",
                    "history.at",
                    "runtime_observations.observed_at",
                    "delegation_checks.at",
                ],
                "live_session_api_calls": 0,
                "network_used": False,
            },
            "resolution": "Freshness is evidence-age based only; no OpenCode session API liveness call is made. ACTIVE never proves live process liveness.",
        },
        "Q-004": {
            "question": "Will the documented performance budgets hold on the actual target machine with a 300-task/20-wave fixture?",
            "status": "PENDING_MEASUREMENT",
            "evidence": {
                "fixture": fixture_evidence,
                "budgets_ms": {
                    "projects_p95": 250,
                    "project_detail_p95": 300,
                    "workflow_p95": 500,
                    "activity_limit_100_p95": 150,
                    "activity_limit_500_p95": 300,
                    "initial_render_300_nodes": 3000,
                    "layout_300_nodes": 150,
                },
                "platform": {
                    "system": platform.system(),
                    "release": platform.release(),
                    "machine": platform.machine(),
                },
                "measurement_tasks": ["T-022A", "T-030"],
            },
            "resolution": "Fixtures are generated deterministically in temp roots; T-022A/T-030 measure budgets and record honest misses with mitigation.",
        },
        "Q-005": {
            "question": "How should the projects overview avoid spawning orchctl validate for every project while still showing useful health?",
            "status": "DESIGNED",
            "evidence": {
                "overview_source": "state.json-only lightweight readiness",
                "overview_spawns_orchctl": False,
                "authoritative_health_route": "/api/projects/{projectId}/health",
                "validation_commands": ["validate", "recover", "status"],
            },
            "resolution": "/api/projects derives lightweight status from canonical state only and labels it; authoritative validation is fetched lazily per project revision via /health.",
        },
        "Q-006": {
            "question": "How should project write races during orchctl save_state be presented without flicker or misleading validation errors?",
            "status": "DESIGNED",
            "evidence": {
                "state_read": "atomic single-read snapshot with pre-existing shared lock only",
                "derived_documents": "labeled derived, fetched independently with their own revision",
                "health_cache_key": "state revision + lstat/no-follow input metadata fingerprint",
                "derived_docs_authoritative": False,
            },
            "resolution": "Structured APIs read state.json atomically; derived Markdown is labeled and may briefly lag; health results are keyed to observed revision and refreshed when it changes.",
        },
    }
    return {
        "schema_version": SCHEMA_VERSION,
        "tool": "dashboard-preflight",
        "read_only": True,
        "installs_performed": False,
        "network_used": False,
        "writes_performed": False,
        "python": python_info,
        "node": node,
        "browser": browser,
        "a11y": a11y,
        "questions": questions,
        "fallbacks": {
            "frontend_tests": "node --test when Node >=20; otherwise restricted browser harness",
            "accessibility": "preinstalled browser/a11y tooling when present; otherwise manual WCAG 2.2 AA checklist and harness evidence",
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only dashboard test environment preflight probe")
    parser.add_argument("--json", action="store_true", help="emit JSON report (default)")
    parser.parse_args(argv)
    report = collect_preflight()
    sys.stdout.write(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
