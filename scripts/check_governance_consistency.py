#!/usr/bin/env python3
"""Read-only consistency checks for governance claims, test counts and CLI examples."""
from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.exists() else ""


def current_test_count(root: Path) -> int:
    try:
        suite = unittest.TestLoader().discover(str(root / "orchestration" / "tests"), pattern="test_*.py")
        return suite.countTestCases()
    except Exception:
        return 0


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    errors: list[str] = []
    quality = read(root / "QUALITY_GATES.md")
    status = read(root / "PROJECT_STATUS.md")
    handoff = read(root / "HANDOFF.md")
    plan = read(root / "PROJECT_PLAN.md")
    arch = read(root / "audit" / "06_architecture_review.md")
    final = read(root / "audit" / "09_final_readiness.md")
    report = read(root / "FINAL_REPORT_DE.md")
    perf = read(root / "audit" / "verification" / "performance-measurements.md")
    docs_testing = read(root / "docs" / "testing.md")

    pending_marker = re.compile(r"(?i)\b(pending|in progress)\b")
    arch_pending = bool(pending_marker.search(arch))
    final_pending = bool(pending_marker.search(final))

    def norm(text: str) -> str:
        return re.sub(r"\s+", " ", text)

    if re.search(r"(?i)\|\s*Independent architecture review[^|]*\|\s*PASS\s*\|", quality) and arch_pending:
        errors.append("QUALITY_GATES claims architecture review PASS while audit/06 still reports pending/in-progress")
    if re.search(r"(?i)\|\s*Final user-centric acceptance review\s*\|\s*PASS\s*\|", quality) and final_pending:
        errors.append("QUALITY_GATES claims final acceptance PASS while audit/09 still reports pending/in-progress")
    if re.search(r"(?i)\|\s*Independent architecture review[^|]*\|\s*PASS\s*\|", quality) and not re.search(
            r"(?i)final[^\n]*verdict[^\n]*PASS|returned\s+\*\*Verdict:\s*PASS", arch):
        errors.append("QUALITY_GATES claims architecture review PASS but audit/06 has no final PASS verdict")
    if re.search(r"(?i)\|\s*Final user-centric acceptance review\s*\|\s*PASS\s*\|", quality) and not (
            re.search(r"(?i)verdict:\s*\*{0,2}\s*PASS", final) and "ACCEPTED WITH LIMITATIONS" in final):
        errors.append("QUALITY_GATES claims final acceptance PASS but audit/09 has no final PASS/ACCEPTED WITH LIMITATIONS result")
    if re.search(r"(?im)^\s*-\s*\[x\]\s*.*independent review", quality) and (arch_pending or final_pending):
        errors.append("QUALITY_GATES checks the independent-review DoD item while a review is pending/in-progress")

    for name, text in (("PROJECT_STATUS.md", status), ("HANDOFF.md", handoff), ("PROJECT_PLAN.md", plan)):
        flat = norm(text)
        if re.search(r"(?i)(final (independent )?acceptance review is recorded|review is recorded in `?audit/09|final user-centric acceptance review (is|was) (pass|recorded))", flat) and final_pending:
            errors.append(f"{name} claims final acceptance recorded/PASS while audit/09 reports pending/in-progress")
        plan_has_implemented = bool(re.search(r"(?im)^\|\s*TASK-\d+\s*\|[^\n]*\|\s*IMPLEMENTED\s*\|", plan))
        if re.search(r"(?i)all delivery tasks task-001 through task-006 are verified", flat) and (
                final_pending or arch_pending or plan_has_implemented):
            errors.append(f"{name} claims all tasks VERIFIED while reviews are pending or plan has IMPLEMENTED tasks")
    if re.search(r"(?i)TASK-003[^\n]*\bVERIFIED\b", plan) and arch_pending:
        errors.append("PROJECT_PLAN marks TASK-003 VERIFIED while audit/06 reports pending/in-progress")
    if re.search(r"(?i)TASK-006[^\n]*\bVERIFIED\b", plan) and final_pending:
        errors.append("PROJECT_PLAN marks TASK-006 VERIFIED while audit/09 reports pending/in-progress")

    count = current_test_count(root)
    if count:
        for name, text in (("QUALITY_GATES.md", quality), ("PROJECT_STATUS.md", status), ("HANDOFF.md", handoff),
                           ("PROJECT_PLAN.md", plan), ("FINAL_REPORT_DE.md", report), ("docs/testing.md", docs_testing),
                           ("audit/verification/performance-measurements.md", perf)):
            for match in re.finditer(r"\b(\d+)[- ](?:automatisierte[n]? )?tests?\b", text, re.I):
                if int(match.group(1)) != count:
                    errors.append(f"{name} mentions '{match.group(0)}' but current test suite has {count} tests")

    # All documented `--project` usage must use the global option before the subcommand.
    for path in [root / "docs", root / ".opencode" / "skills"]:
        for md in path.rglob("*.md") if path.exists() else []:
            text = norm(md.read_text(encoding="utf-8", errors="replace"))
            if re.search(r"orchctl\.py\s+(status|show|validate|recover|render)\s+--project", text):
                errors.append(f"{md.relative_to(root)} documents --project after the subcommand")
    for name, text in (("FINAL_REPORT_DE.md", report), ("HANDOFF.md", handoff), ("PROJECT_STATUS.md", status)):
        if re.search(r"orchctl\.py\s+(status|show|validate|recover|render)\s+--project", text):
            errors.append(f"{name} documents --project after the subcommand")

    # Test names cited in docs/testing.md must exist in the test files.
    test_sources = "\n".join(p.read_text(encoding="utf-8", errors="replace")
                             for p in (root / "orchestration" / "tests").glob("test_*.py"))
    module_names = {"test_orchctl", "test_agent_definitions", "test_orchctl_units"}
    for name in sorted(set(re.findall(r"\b(test_[a-zA-Z0-9_]+)\b", docs_testing))):
        if name in module_names:
            continue
        if f"def {name}(" not in test_sources:
            errors.append(f"docs/testing.md cites nonexistent test {name}")

    if errors:
        for error in errors:
            print(f"FAIL consistency: {error}")
        print(f"SUMMARY fail={len(errors)} overall=FAIL")
        return 1
    print(f"PASS governance claims, counts ({count} tests), test names and CLI examples are consistent")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
