"""Unittest discovery entry point for the Phase 2 accessibility checks (T-053).

``dashboard/tests/phase2_accessibility_checks.py`` is a diagnostic/executable
module whose filename is not matched by the canonical
``python3 -m unittest discover -s dashboard/tests -t .`` pattern.  This wrapper
exposes its checks as a discovered ``TestCase`` so the canonical full-suite
verification executes the static, Node-wrapper, contrast and served-shell
real-browser accessibility checks and fails if any check reports ``FAIL`` or a
non-failing-by-design ``GAP``.  The underlying collector is fail-closed: an empty
gap set is required for the gate to pass.
"""
from __future__ import annotations

import contextlib
import io
import sys
import unittest
from unittest import mock

# Restricted test shells may reject `PYTHONDONTWRITEBYTECODE=1 python3 -B`;
# stop this process writing bytecode for the remaining dashboard imports.
sys.dont_write_bytecode = True

from dashboard.tests import phase2_accessibility_checks as _checks  # noqa: E402


class TestPhase2Accessibility(_checks.Phase2AccessibilityChecks):
    """Discovered wrapper running the fail-closed Phase 2 accessibility suite."""


class TestCheckCollectorFailClosed(unittest.TestCase):
    """A GAP must fail the collector, tests and CLI exit status."""

    def test_gap_makes_collector_not_ok_and_summary_fail(self) -> None:
        collector = _checks.CheckCollector()
        collector.check("demo.pass", True)
        collector.gap("demo.gap", "any gap must fail closed")
        self.assertFalse(collector.ok)
        self.assertEqual(collector.failed, 0)
        self.assertEqual(len(collector.gaps), 1)
        summary = "\n".join(collector.summary_lines(verbose=False))
        self.assertIn("Phase 2 accessibility checks: FAIL", summary)
        self.assertIn("1 gaps", summary)

    def test_main_exits_nonzero_when_only_gap_present(self) -> None:
        collector = _checks.CheckCollector()
        collector.check("demo.pass", True)
        collector.gap("demo.gap", "any gap must fail closed")
        stream = io.StringIO()
        with mock.patch.object(_checks, "run_all_checks", return_value=collector), contextlib.redirect_stdout(stream):
            exit_code = _checks.main()
        self.assertEqual(exit_code, 1)
        self.assertIn("Phase 2 accessibility checks: FAIL", stream.getvalue())

    def test_main_exits_zero_only_when_no_fail_or_gap(self) -> None:
        collector = _checks.CheckCollector()
        collector.check("demo.pass", True)
        stream = io.StringIO()
        with mock.patch.object(_checks, "run_all_checks", return_value=collector), contextlib.redirect_stdout(stream):
            exit_code = _checks.main()
        self.assertEqual(exit_code, 0)
        self.assertIn("Phase 2 accessibility checks: PASS", stream.getvalue())


if __name__ == "__main__":
    unittest.main()
