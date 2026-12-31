"""Unit tests for pure helpers in orchctl (patterns, protection, glob matching)."""
from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("orchctl_module", REPO / "orchestration" / "orchctl.py")
orchctl = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(orchctl)


class PatternTests(unittest.TestCase):
    def test_wildcard_prefix_overlap_detected(self):
        for a, b in [
            ("src/a*.py", "src/ab*.py"),
            ("src/foo*", "src/foobar*"),
            ("src/**", "src/api/**"),
            ("src/a?.py", "src/ab.py"),
            ("src/[ab]*.py", "src/b*.py"),
            ("**", "any/path.py"),
        ]:
            self.assertTrue(orchctl.patterns_overlap(a, b), f"expected overlap: {a} vs {b}")
            self.assertTrue(orchctl.patterns_overlap(b, a), f"expected symmetric overlap: {b} vs {a}")

    def test_disjoint_patterns_do_not_overlap(self):
        for a, b in [
            ("src/a.py", "src/b.py"),
            ("src/api/**", "tests/**"),
            ("docs/*.md", "src/*.py"),
            ("src/a*.py", "tests/a*.py"),
        ]:
            self.assertFalse(orchctl.patterns_overlap(a, b), f"unexpected overlap: {a} vs {b}")

    def test_glob_matching_semantics(self):
        self.assertTrue(orchctl.path_matches("src/a.py", "src/*.py"))
        self.assertTrue(orchctl.path_matches("src/api/a.py", "src/**"))
        self.assertTrue(orchctl.path_matches("a.md", "**/*.md"))
        self.assertFalse(orchctl.path_matches("src/api/a.py", "src/*.py"))

    def test_protected_and_secret_paths(self):
        for path in (".autonomous/projects/p/state.json", ".opencode/agents/x.md",
                     "orchestration/orchctl.py", "scripts/x.py", "opencode.json", ".git/config",
                     ".env", ".env.local", "config/.env.production", "certs/key.pem", "id_rsa"):
            self.assertTrue(orchctl.is_protected_file_path(path), path)
        self.assertFalse(orchctl.is_protected_file_path(".env.example"))
        self.assertFalse(orchctl.is_protected_file_path("src/app.py"))
        self.assertFalse(orchctl.is_protected_file_path("docs/README.md"))


class EvidenceRedactionTests(unittest.TestCase):
    def test_no_full_session_ids_in_audit_or_logs(self):
        import re
        pattern = re.compile(r"ses_[A-Za-z0-9]{20,}")
        findings = []
        for base in ("audit", "logs"):
            base_path = REPO / base
            if not base_path.exists():
                continue
            for path in base_path.rglob("*"):
                if not path.is_file() or path.is_symlink():
                    continue
                if path.suffix not in (".md", ".json", ".txt", ".log", ".out", ".err"):
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
                for match in pattern.findall(text):
                    # Placeholder forms used in design docs are allowed.
                    if match.startswith(("ses_test_", "ses_smoke_", "ses_review_")):
                        continue
                    findings.append(f"{path.relative_to(REPO)}:{match[:12]}...")
        self.assertEqual(findings, [], "full session identifiers leaked into evidence/logs")


if __name__ == "__main__":
    unittest.main()
