"""Unit tests for config, sanitized errors, path containment and read-only store."""
from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from dashboard import config as cfg
from dashboard import errors, paths, store
from dashboard.config import DashboardConfig


FIXED_TIME = datetime(2026, 12, 30, 12, 0, 0, tzinfo=timezone.utc)


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2), encoding="utf-8")


def make_state(project_id: str = "alpha", **overrides: object) -> dict:
    state = {
        "schema_version": 1,
        "project_id": project_id,
        "stage": "EXECUTING",
        "current_wave": "W1",
        "wave_order": ["W1"],
        "tasks": {
            "T-001": {
                "id": "T-001",
                "wave": "W1",
                "status": "IN_PROGRESS",
                "agent": "backend-engineer",
                "agent_profile": "backend-engineer",
                "depends_on": [],
            }
        },
        "waves": {
            "W1": {
                "id": "W1",
                "status": "IN_PROGRESS",
                "tasks": ["T-001"],
                "depends_on": [],
                "generation": 1,
            }
        },
        "reviews": [],
        "history": [],
        "project": {
            "model_lock": {
                "model_id": "provider/model#default",
                "version": 1,
                "delegation_checks": [],
                "runtime_observations": [],
                "violations": [],
            }
        },
    }
    state.update(overrides)
    return state


def make_project(root: Path, project_id: str, state: dict | None = None, config: dict | None = None) -> Path:
    pdir = root / ".autonomous" / "projects" / project_id
    pdir.mkdir(parents=True, exist_ok=True)
    payload = state if state is not None else make_state(project_id)
    write_json(pdir / "state.json", payload)
    if config is not None:
        write_json(pdir / "config.json", config)
    else:
        write_json(pdir / "config.json", {"project_id": project_id})
    return pdir


def fingerprint_tree(root: Path) -> dict[str, tuple]:
    """Hash files (content/mode/mtime/size) and record directories/symlinks."""
    result: dict[str, tuple] = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        for name in sorted(dirnames):
            path = current / name
            rel = path.relative_to(root).as_posix()
            st = os.lstat(path)
            if stat.S_ISLNK(st.st_mode):
                result[rel] = ("symlink", os.readlink(path))
            elif stat.S_ISDIR(st.st_mode):
                result[rel] = ("dir", st.st_mode & 0o777)
        for name in sorted(filenames):
            path = current / name
            rel = path.relative_to(root).as_posix()
            st = os.lstat(path)
            if stat.S_ISLNK(st.st_mode):
                result[rel] = ("symlink", os.readlink(path))
            elif stat.S_ISREG(st.st_mode):
                try:
                    digest = hashlib.sha256(path.read_bytes()).hexdigest()
                except OSError:
                    digest = "<unreadable>"
                result[rel] = ("file", digest, st.st_mode & 0o777, st.st_mtime_ns, st.st_size)
    return result


class ConfigTests(unittest.TestCase):
    def test_numeric_limits_budgets_timeouts_and_allowlists_exposed(self) -> None:
        self.assertTrue(cfg.DASHBOARD_VERSION)
        self.assertEqual(cfg.DEFAULT_PORT, 8787)
        self.assertEqual(cfg.LOOPBACK_BIND_HOSTS, ("127.0.0.1", "::1"))
        self.assertIn("localhost", cfg.LOOPBACK_HOST_NAMES)
        self.assertEqual(cfg.FRESHNESS_ACTIVE_TTL_SECONDS, 120)
        self.assertEqual(cfg.FRESHNESS_STALE_TTL_SECONDS, 600)
        self.assertEqual(cfg.ACTIVITY_DEFAULT_LIMIT, 100)
        self.assertEqual(cfg.ACTIVITY_MAX_LIMIT, 500)
        self.assertEqual(cfg.ACTIVITY_LIMIT_BUDGET_MS, {100: 150, 500: 300})
        self.assertEqual(cfg.ACTIVITY_BODY_BUDGET_BYTES, {100: 256 * 1024, 500: 512 * 1024})
        self.assertIsInstance(cfg.DOCUMENT_SIZE_CAP_BYTES, int)
        self.assertGreater(cfg.DOCUMENT_SIZE_CAP_BYTES, 62500)
        self.assertEqual(cfg.WORKFLOW_MAX_PAYLOAD_BYTES, 1024 * 1024)
        self.assertEqual(cfg.TASK_DETAIL_MAX_PAYLOAD_BYTES, 128 * 1024)
        self.assertEqual(cfg.SSE_POLL_INTERVAL_SECONDS, 1.0)
        self.assertEqual(cfg.SSE_HEARTBEAT_SECONDS, 15.0)
        self.assertEqual(cfg.SSE_RETRY_MS, 2000)
        self.assertEqual(cfg.SSE_MAX_CONNECTIONS_PER_PROJECT, 32)
        self.assertGreater(cfg.SSE_WRITE_TIMEOUT_SECONDS, 0)
        self.assertEqual(cfg.HTTP_MAX_WORKERS, 64)
        self.assertGreater(cfg.HTTP_SOCKET_READ_TIMEOUT_SECONDS, 0)
        self.assertGreater(cfg.HTTP_SOCKET_WRITE_TIMEOUT_SECONDS, 0)
        self.assertEqual(cfg.ORCHCTL_COMBINED_DEADLINE_SECONDS, 3.0)
        self.assertEqual(cfg.ORCHCTL_SEMAPHORE_MAX, 2)
        self.assertEqual(cfg.ORCHCTL_DEBOUNCE_SECONDS, 5.0)
        self.assertGreater(cfg.ORCHCTL_CACHE_TTL_SECONDS, 0)
        self.assertGreater(cfg.ORCHCTL_CACHE_MAX_ENTRIES, 0)
        self.assertIn("default-src 'self'", cfg.CONTENT_SECURITY_POLICY)
        self.assertIn("frame-ancestors 'none'", cfg.CONTENT_SECURITY_POLICY)
        self.assertEqual(cfg.SECURITY_HEADERS["X-Content-Type-Options"], "nosniff")
        self.assertEqual(cfg.SECURITY_HEADERS["Referrer-Policy"], "no-referrer")
        self.assertEqual(cfg.SECURITY_HEADERS["X-Frame-Options"], "DENY")
        self.assertEqual(cfg.SECURITY_HEADERS["Cross-Origin-Resource-Policy"], "same-origin")
        self.assertEqual(cfg.PHASE_TAGS, ("phase2", "phase3"))
        self.assertEqual(cfg.ALLOWED_HTTP_METHODS, ("GET", "HEAD"))
        self.assertIn("/api/projects", cfg.ROUTE_ALLOWLISTS["phase2"])
        self.assertIn("/api/projects/{projectId}/workflow", cfg.ROUTE_ALLOWLISTS["phase3"])
        self.assertIn("session_id", cfg.SESSION_IDENTITY_KEYS)
        self.assertIn("plugin_token_sha256", cfg.TOKEN_HASH_FIELDS)

    def test_dashboard_config_injectable_seam_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            static = root / "static"
            clock = lambda: FIXED_TIME  # noqa: E731
            dc = DashboardConfig(data_root=root, static_root=static, clock=clock, port=0)
            self.assertEqual(dc.data_root, root)
            self.assertEqual(dc.static_root, static)
            self.assertIs(dc.clock, clock)
            self.assertEqual(dc.port, 0)
            self.assertEqual(dc.host, "127.0.0.1")
            self.assertEqual(cfg.is_loopback_bind_host(":1"), False)
            self.assertEqual(cfg.is_loopback_bind_host("::1"), True)
            self.assertEqual(cfg.is_loopback_bind_host("0.0.0.0"), False)
            with self.assertRaises(ValueError):
                DashboardConfig(data_root=root, host="0.0.0.0")
            with self.assertRaises(ValueError):
                DashboardConfig(data_root=root, port=70000)


class PathValidationTests(unittest.TestCase):
    def test_project_id_canonical_charset_and_max_length(self) -> None:
        valid = [
            "a",
            "proj-1",
            "proj_1.2",
            "20261230-phase-2-phase-3-autonomous-orche",
            "a" + "b" * 127,
        ]
        for value in valid:
            self.assertEqual(paths.validate_project_id(value), value)
        invalid = [
            "",
            ".hidden",
            "-bad",
            "a/b",
            "a\\b",
            "..",
            ".",
            "a%2fb",
            "a\x00b",
            "a b",
            "a" * 129,
            "ä",
            "../x",
            "secrets.yaml",
        ]
        for value in invalid:
            with self.subTest(value=value):
                with self.assertRaises(paths.PathValidationError):
                    paths.validate_project_id(value)

    def test_task_and_wave_ids_distinct_from_project_ids(self) -> None:
        self.assertEqual(paths.validate_task_id("T-001"), "T-001")
        self.assertEqual(paths.validate_task_id("T-022A"), "T-022A")
        self.assertEqual(paths.validate_task_id("task_1"), "task_1")
        self.assertEqual(paths.validate_task_id("a" * 64), "a" * 64)
        self.assertEqual(paths.validate_wave_id("W1"), "W1")
        for value in ("", "T.001", "T-001/x", "-T", "a" * 65, "T-001\x00", "T-001%2f"):
            with self.subTest(value=value):
                with self.assertRaises(paths.PathValidationError):
                    paths.validate_task_id(value)
        # Dots are valid in project ids but never in task/wave ids.
        self.assertEqual(paths.validate_project_id("project.v1"), "project.v1")
        with self.assertRaises(paths.PathValidationError):
            paths.validate_task_id("project.v1")

    def test_relative_path_rejects_traversal_encoding_and_malformed_paths(self) -> None:
        self.assertEqual(paths.validate_relative_path("foo/bar.txt"), "foo/bar.txt")
        self.assertEqual(
            paths.validate_relative_path(".autonomous/projects/alpha/state.json"),
            ".autonomous/projects/alpha/state.json",
        )
        cases = {
            "../x": "path_traversal",
            "a/../b": "path_traversal",
            "..": "path_traversal",
            "/etc/passwd": "path_traversal",
            "C:/Windows/x": "path_traversal",
            "a\\b": "backslash_path",
            "a/\x00b": "nul_byte",
            "a//b": "duplicate_slash",
            "a/b/": "path_traversal",
            "./a": "path_traversal",
            "%2e%2e%2fetc": "encoded_path",
            "foo%2fbar": "encoded_path",
            "a" * 513: "path_too_long",
        }
        for raw, code in cases.items():
            with self.subTest(raw=raw):
                with self.assertRaises(paths.PathValidationError) as caught:
                    paths.validate_relative_path(raw)
                self.assertEqual(caught.exception.code, code)

    def test_secret_env_and_token_paths_rejected(self) -> None:
        for value in (
            ".opencode/plugins/.runtime-token",
            "./.opencode/plugins/.runtime-token",
            "/home/user/.opencode/plugins/.runtime-token",
            ".env",
            "config/.env.local",
            "config/.env",
            "id_rsa",
            "id_ed25519.pub",
            "secret.key",
            "cert.pem",
            "store.p12",
            "secrets.yaml",
            "credentials.json",
            ".aws/credentials",
            "foo/.npmrc",
            "foo/.netrc",
        ):
            with self.subTest(value=value):
                self.assertTrue(paths.is_secret_path(value))
        for value in (
            ".env.example",
            ".opencode/plugins/model-lock.ts",
            "orchestration/config.json",
            "dashboard/app.py",
            "QUALITY/notes.md",
            "secretary.txt",
        ):
            with self.subTest(value=value):
                self.assertFalse(paths.is_secret_path(value))

    def test_document_allowlist_fixed_quality_tasks_and_rejections(self) -> None:
        for doc in cfg.FIXED_PROJECT_DOCUMENTS:
            self.assertEqual(paths.canonical_document_id(doc), doc)
        for doc in ("QUALITY/notes.md", "QUALITY/v1.2_a-b.md", "TASKS/T-001.md", "TASKS/T-022A.md"):
            self.assertEqual(paths.canonical_document_id(doc), doc)
        self.assertEqual(
            paths.project_document_relpath("project.v1", "QUALITY/notes.md"),
            ".autonomous/projects/project.v1/QUALITY/notes.md",
        )
        invalid = (
            "state.json",
            "TASKS/T.001.md",
            "TASKS/../state.json",
            "TASKS/T-001/extra.md",
            "QUALITY/sub/x.md",
            "QUALITY/.hidden.md",
            "QUALITY/x.txt",
            "REVIEWS/planning/x.json",
            "/IDEA.md",
            "IDEA%2emd",
            ".env",
            ".opencode/plugins/.runtime-token",
            "TASKS//T-001.md",
            "QUALITY//x.md",
            "TASKS/T-001.md\x00",
            "TASKS/T-001.md/",
            "TASKS/T-001\\x.md",
            "QUALITY/file.name.with.long.md" + "a" * 300,
        )
        for doc in invalid:
            with self.subTest(doc=doc):
                with self.assertRaises(paths.PathValidationError):
                    paths.canonical_document_id(doc)

    def test_safe_read_rejects_secret_and_content_paths_before_open(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel, code in (
                (".opencode/plugins/.runtime-token", "secret_path_rejected"),
                (".opencode/plugins/model-lock.ts", "secret_path_rejected"),
                (".git/config", "secret_path_rejected"),
                (".env", "secret_path_rejected"),
                ("../outside", "path_traversal"),
            ):
                with self.subTest(rel=rel):
                    with self.assertRaises(paths.PathValidationError) as caught:
                        paths.safe_read_bytes(root, rel)
                    self.assertEqual(caught.exception.code, code)
            self.assertEqual(fingerprint_tree(root), {})

    def test_symlink_components_and_state_files_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            outside = root / "outside"
            outside.mkdir()
            (outside / "secret.txt").write_text("CANARY", encoding="utf-8")
            write_json(outside / "state.json", make_state("alpha"))

            project_dir = root / ".autonomous" / "projects" / "alpha"
            project_dir.mkdir(parents=True)
            state_link = project_dir / "state.json"
            state_link.symlink_to(outside / "state.json")
            with self.assertRaises(paths.PathValidationError) as caught:
                paths.safe_read_bytes(root, ".autonomous/projects/alpha/state.json")
            self.assertEqual(caught.exception.code, "symlink_rejected")

            linkdir = project_dir / "docs"
            linkdir.symlink_to(outside, target_is_directory=True)
            with self.assertRaises(paths.PathValidationError) as caught:
                paths.safe_read_bytes(root, ".autonomous/projects/alpha/docs/secret.txt")
            self.assertEqual(caught.exception.code, "symlink_rejected")

            symlink_project = root / ".autonomous" / "projects" / "beta"
            symlink_project.symlink_to(outside, target_is_directory=True)
            with self.assertRaises(paths.PathValidationError) as caught:
                paths.safe_project_directory(root, "beta")
            self.assertEqual(caught.exception.code, "symlink_rejected")
            # alpha itself is a real directory even though its state file is a symlink.
            self.assertTrue(project_dir.is_dir())
            self.assertEqual(paths.safe_project_directory(root, "alpha"), project_dir)

    def test_lstat_no_follow_metadata_rejects_symlinks_and_secret_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "orchestration" / "config.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text('{"schema_version": 1}\n', encoding="utf-8")
            meta = paths.lstat_no_follow(root, "orchestration/config.json")
            self.assertEqual(meta["type"], "file")
            self.assertEqual(meta["path"], "orchestration/config.json")
            self.assertEqual(meta["size"], config_path.stat().st_size)
            self.assertGreater(meta["mtime_ns"], 0)
            self.assertGreater(meta["inode"], 0)
            self.assertGreater(meta["device"], 0)
            self.assertIsInstance(meta["mode"], int)

            # Non-secret control-plane metadata is allowed without content reads.
            model_lock = root / ".opencode" / "plugins" / "model-lock.ts"
            model_lock.parent.mkdir(parents=True)
            model_lock.write_text("MODEL_LOCK_PLUGIN_V1\n", encoding="utf-8")
            self.assertEqual(
                paths.lstat_no_follow(root, ".opencode/plugins/model-lock.ts")["type"],
                "file",
            )

            # Secret paths are rejected even if they exist.
            token = root / ".opencode" / "plugins" / ".runtime-token"
            token.write_text("0" * 64 + "\n", encoding="utf-8")
            for rel in (
                ".opencode/plugins/.runtime-token",
                ".env",
                ".env.local",
                "id_rsa",
                "secret.key",
            ):
                with self.subTest(rel=rel):
                    with self.assertRaises(paths.PathValidationError) as caught:
                        paths.lstat_no_follow(root, rel)
                    self.assertEqual(caught.exception.code, "secret_path_rejected")

            # Symlink final and intermediate components are rejected.
            outside = root / "outside"
            outside.mkdir()
            (outside / "data.json").write_text("{}", encoding="utf-8")
            link_file = root / "orchestration" / "link.json"
            link_file.symlink_to(outside / "data.json")
            with self.assertRaises(paths.PathValidationError) as caught:
                paths.lstat_no_follow(root, "orchestration/link.json")
            self.assertEqual(caught.exception.code, "symlink_rejected")
            link_dir = root / "orchestration" / "linkdir"
            link_dir.symlink_to(outside, target_is_directory=True)
            with self.assertRaises(paths.PathValidationError) as caught:
                paths.lstat_no_follow(root, "orchestration/linkdir/data.json")
            self.assertEqual(caught.exception.code, "symlink_rejected")

            # Missing / directory handling.
            with self.assertRaises(paths.PathValidationError) as caught:
                paths.lstat_no_follow(root, "orchestration/missing.json")
            self.assertEqual(caught.exception.code, "not_found")
            with self.assertRaises(paths.PathValidationError) as caught:
                paths.lstat_no_follow(root, "orchestration")
            self.assertEqual(caught.exception.code, "not_regular_file")
            self.assertEqual(
                paths.lstat_no_follow(root, "orchestration", allow_directory=True)["type"],
                "directory",
            )
            many = paths.lstat_metadata_many(root, ["orchestration/config.json"])
            self.assertIn("orchestration/config.json", many)


class ErrorEnvelopeTests(unittest.TestCase):
    def test_error_and_success_envelopes_and_status_mapping(self) -> None:
        env = errors.make_error(
            "invalid_project_id",
            "bad id",
            generated_at=FIXED_TIME,
            revision="sha256:abc",
            clock=lambda: FIXED_TIME,
        )
        self.assertEqual(env["ok"], False)
        self.assertIsNone(env["data"])
        self.assertEqual(env["error"]["code"], "invalid_project_id")
        self.assertEqual(env["error"]["message"], "bad id")
        self.assertEqual(env["generated_at"], "2026-12-30T12:00:00+00:00")
        self.assertEqual(env["revision"], "sha256:abc")
        self.assertEqual(errors.status_for_error("invalid_project_id"), 400)
        self.assertEqual(errors.status_for_error("not_found"), 404)
        self.assertEqual(errors.status_for_error("method_not_allowed"), 405)
        self.assertEqual(errors.status_for_error("payload_too_large"), 413)
        self.assertEqual(errors.status_for_error("internal_error"), 500)
        self.assertEqual(errors.status_for_error("degraded"), 503)
        self.assertEqual(errors.status_for_error("unknown_code"), 500)

        ok_env = errors.success_envelope({"x": 1}, generated_at=FIXED_TIME, revision="r")
        self.assertEqual(ok_env["ok"], True)
        self.assertEqual(ok_env["data"], {"x": 1})
        self.assertIsNone(ok_env["error"])
        self.assertEqual(ok_env["generated_at"], "2026-12-30T12:00:00+00:00")

        err = errors.DashboardError("not_found", "missing", revision="r1")
        self.assertEqual(err.status, 404)
        self.assertEqual(err.to_envelope(generated_at=FIXED_TIME)["revision"], "r1")
        json.dumps(env)

    def test_sanitize_error_text_scrubs_tracebacks_paths_sessions_and_tokens(self) -> None:
        traceback_text = (
            "Traceback (most recent call last):\n"
            '  File "/home/user/orchestor/app.py", line 12, in run\n'
            "    raise RuntimeError('boom')\n"
            "RuntimeError: cannot read /home/user/orchestor/.autonomous/state.json\n"
        )
        traceback_cleaned = errors.sanitize_error_text(
            traceback_text,
            data_root="/home/user/orchestor",
            max_length=1000,
        )
        self.assertNotIn("Traceback", traceback_cleaned)
        self.assertNotIn("/home/user", traceback_cleaned)
        self.assertNotIn("\n", traceback_cleaned)
        self.assertIn("<traceback removed>", traceback_cleaned)

        raw = (
            "cannot read /home/user/orchestor/.autonomous/state.json "
            "or C:\\Users\\me\\secret.txt; session ses_AbC123xyz; "
            ".opencode/plugins/.runtime-token plugin_token_sha256=" + "a" * 64 + "\n"
        )
        cleaned = errors.sanitize_error_text(
            raw,
            data_root="/home/user/orchestor",
            max_length=1000,
        )
        for forbidden in (
            "Traceback",
            "/home/user",
            "C:\\Users",
            ".opencode/plugins/.runtime-token",
            "a" * 64,
            "ses_AbC123xyz",
            "\n",
        ):
            self.assertNotIn(forbidden, cleaned)
        self.assertIn("<redacted>", cleaned)
        self.assertLessEqual(len(cleaned), 1000)

        long_text = "x" * 2000
        self.assertLessEqual(len(errors.sanitize_error_text(long_text, max_length=50)), 50)
        self.assertEqual(errors.sanitize_error_text(""), "error")
        self.assertEqual(errors.sanitize_error_text("   \n\x00  "), "error")

    def test_details_sanitized_and_sensitive_keys_omitted(self) -> None:
        env = errors.make_error(
            "degraded",
            "bad path /tmp/secret/state.json",
            details={
                "reason": "error in /tmp/secret/state.json",
                "session_id": "ses_should_not_leak",
                "plugin_token_sha256": "a" * 64,
                "nested": {"token": "secret", "count": 2, "other": "ok"},
            },
            data_root="/tmp/secret",
        )
        serialized = json.dumps(env)
        self.assertNotIn("/tmp/secret", serialized)
        self.assertNotIn("ses_should_not_leak", serialized)
        self.assertNotIn("a" * 64, serialized)
        self.assertNotIn("session_id", env["error"].get("details", {}))
        self.assertNotIn("plugin_token_sha256", env["error"].get("details", {}))
        self.assertNotIn("token", env["error"]["details"]["nested"])
        self.assertEqual(env["error"]["details"]["nested"]["count"], 2)

    def test_utc_iso_formats_naive_and_aware_timestamps(self) -> None:
        self.assertEqual(
            errors.utc_iso(datetime(2026, 1, 2, 3, 4, 5)),
            "2026-01-02T03:04:05+00:00",
        )
        aware = datetime(2026, 1, 2, 4, 4, 5, tzinfo=timezone.utc)
        self.assertEqual(errors.utc_iso(aware), "2026-01-02T04:04:05+00:00")
        self.assertEqual(errors.utc_iso(clock=lambda: FIXED_TIME), "2026-12-30T12:00:00+00:00")


class StoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.dc = DashboardConfig(
            data_root=self.root,
            static_root=self.root / "dashboard" / "static",
            clock=lambda: FIXED_TIME,
            port=0,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_read_only_snapshot_without_preexisting_lock_creates_nothing(self) -> None:
        make_project(self.root, "alpha")
        before = fingerprint_tree(self.root)
        snapshot = store.load_snapshot(self.dc, "alpha")
        after = fingerprint_tree(self.root)
        self.assertEqual(before, after)
        self.assertFalse(snapshot.lock_acquired)
        self.assertFalse((self.root / ".autonomous" / ".lock").exists())
        self.assertEqual(snapshot.revision, store.compute_revision(
            (self.root / ".autonomous/projects/alpha/state.json").read_bytes()
        ))
        self.assertEqual(snapshot.loaded_at, "2026-12-30T12:00:00+00:00")
        self.assertEqual(snapshot.config, {"project_id": "alpha"})
        self.assertIsInstance(snapshot.index, store.SnapshotIndex)

        # Listing is also read-only and does not create a lock.
        before_list = fingerprint_tree(self.root)
        entries = store.list_projects(self.dc)
        self.assertEqual([e.project_id for e in entries], ["alpha"])
        self.assertFalse(entries[0].degraded)
        self.assertEqual(fingerprint_tree(self.root), before_list)

    def test_read_only_snapshot_with_preexisting_regular_lock_shares_readonly(self) -> None:
        make_project(self.root, "alpha")
        lock = self.root / ".autonomous" / ".lock"
        lock.write_text("existing-lock\n", encoding="utf-8")
        os.chmod(lock, 0o644)
        before_stat = os.lstat(lock)
        before = fingerprint_tree(self.root)
        snapshot = store.load_snapshot(self.dc, "alpha")
        after = fingerprint_tree(self.root)
        after_stat = os.lstat(lock)
        self.assertTrue(snapshot.lock_acquired)
        self.assertEqual(before, after)
        self.assertEqual(lock.read_text(encoding="utf-8"), "existing-lock\n")
        self.assertEqual(before_stat.st_mtime_ns, after_stat.st_mtime_ns)
        self.assertEqual(before_stat.st_size, after_stat.st_size)

        # Read-only mode 0444 lock is still usable for a shared flock and never modified.
        os.chmod(lock, 0o444)
        before = fingerprint_tree(self.root)
        snapshot2 = store.load_snapshot(self.dc, "alpha")
        self.assertTrue(snapshot2.lock_acquired)
        self.assertEqual(fingerprint_tree(self.root), before)

    def test_non_regular_or_unusable_lock_is_ignored_without_writes(self) -> None:
        make_project(self.root, "alpha")
        lock = self.root / ".autonomous" / ".lock"
        lock.mkdir()
        before = fingerprint_tree(self.root)
        snapshot = store.load_snapshot(self.dc, "alpha")
        self.assertFalse(snapshot.lock_acquired)
        self.assertEqual(fingerprint_tree(self.root), before)
        lock.rmdir()

        lock.write_text("lock\n", encoding="utf-8")
        if hasattr(os, "geteuid") and os.geteuid() != 0:
            os.chmod(lock, 0o000)
            before = fingerprint_tree(self.root)
            try:
                snapshot = store.load_snapshot(self.dc, "alpha")
                after = fingerprint_tree(self.root)
            finally:
                os.chmod(lock, 0o600)
            self.assertFalse(snapshot.lock_acquired)
            self.assertEqual(before, after)

    def test_symlinked_lock_not_followed_or_modified(self) -> None:
        make_project(self.root, "alpha")
        outside_lock = self.root / "outside-lock"
        outside_lock.write_text("outside\n", encoding="utf-8")
        os.chmod(outside_lock, 0o644)
        before_stat = os.lstat(outside_lock)
        lock = self.root / ".autonomous" / ".lock"
        lock.symlink_to(outside_lock)
        before = fingerprint_tree(self.root)
        snapshot = store.load_snapshot(self.dc, "alpha")
        after = fingerprint_tree(self.root)
        self.assertFalse(snapshot.lock_acquired)
        self.assertEqual(before, after)
        self.assertEqual(outside_lock.read_text(encoding="utf-8"), "outside\n")
        self.assertEqual(os.lstat(outside_lock).st_mtime_ns, before_stat.st_mtime_ns)

    def test_revision_stable_and_changes_with_content(self) -> None:
        pdir = make_project(self.root, "alpha")
        first = store.load_snapshot(self.dc, "alpha")
        second = store.load_snapshot(self.dc, "alpha")
        self.assertEqual(first.revision, second.revision)
        self.assertEqual(first.state_sha256, second.state_sha256)

        changed = make_state("alpha", stage="PLAN_REVIEW")
        write_json(pdir / "state.json", changed)
        third = store.load_snapshot(self.dc, "alpha")
        self.assertNotEqual(first.revision, third.revision)
        self.assertEqual(third.state["stage"], "PLAN_REVIEW")

    def test_single_pass_index_by_task_wave_and_session(self) -> None:
        state = make_state("alpha")
        state["tasks"]["T-002"] = {
            "id": "T-002",
            "wave": "W2",
            "status": "PENDING",
            "agent_profile": "backend-engineer",
        }
        state["waves"]["W2"] = {"id": "W2", "status": "PENDING", "tasks": ["T-002"], "depends_on": ["W1"]}
        ev_task = {
            "at": "2026-12-30T12:00:01+00:00",
            "event": "task_assigned",
            "details": {"task": "T-001", "task_id": "T-001", "wave": "W1", "session_id": "session-alpha"},
        }
        ev_wave = {
            "at": "2026-12-30T12:00:02+00:00",
            "event": "wave_started",
            "details": {"wave": "W1", "generation": 1},
        }
        ev_model = {
            "at": "2026-12-30T12:00:03+00:00",
            "event": "model_runtime_recorded",
            "details": {"task": None, "session": "ses_child", "result": "MATCH"},
        }
        state["history"] = [ev_task, ev_wave, ev_model]
        state["project"]["model_lock"]["runtime_observations"] = [
            {
                "id": "MO-1",
                "task_id": "T-001",
                "session_id": "ses_task",
                "parent_session_id": "ses_parent",
                "observed_at": "2026-12-30T12:00:04+00:00",
            },
            {
                "id": "MO-2",
                "task_id": None,
                "session_id": "ses_parent",
                "observed_at": "2026-12-30T12:00:05+00:00",
            },
        ]
        state["project"]["model_lock"]["delegation_checks"] = [
            {
                "id": "MD-1",
                "task_id": "T-001",
                "parent_session_id": "ses_parent",
                "child_session_id": "ses_child",
                "result": "MATCH",
            },
            {
                "id": "MD-2",
                "task_id": None,
                "parent_session_id": "ses_parent",
                "child_session_id": "ses_rev",
                "result": "MATCH",
            },
        ]
        finding1 = {
            "id": "F-1",
            "severity": "High",
            "component": "task T-001",
            "description": "x",
            "status": "OPEN",
        }
        finding2 = {
            "id": "F-2",
            "severity": "Mid",
            "component": "task T-002",
            "description": "y",
            "status": "OPEN",
        }
        state["reviews"] = [
            {
                "id": "RV-1",
                "phase": "planning",
                "reviewer": "plan-reviewer",
                "dimension": "architecture",
                "verdict": "FAIL",
                "summary": "s",
                "session_id": "ses_rev",
                "findings": [finding1],
            },
            {
                "id": "RV-2",
                "phase": "execution",
                "wave": "W1",
                "wave_generation": 1,
                "reviewer": "code-reviewer",
                "dimension": "code",
                "verdict": "FAIL",
                "summary": "s",
                "session_id": "ses_exec",
                "findings": [finding2],
            },
        ]
        pdir = make_project(self.root, "alpha", state)
        snapshot = store.load_snapshot(self.dc, "alpha")
        index = snapshot.index

        self.assertEqual([e["event"] for e in index.history_by_task["T-001"]], ["task_assigned"])
        self.assertEqual(index.history_by_wave["W1"], [ev_task, ev_wave])
        self.assertEqual(index.history_by_session["session-alpha"], [ev_task])
        self.assertEqual(index.history_by_session["ses_child"], [ev_model])
        self.assertEqual(index.history_by_session["ses_child"], [ev_model])
        self.assertNotIn("T-002", index.history_by_task)

        self.assertEqual(index.observations_by_task["T-001"][0]["id"], "MO-1")
        self.assertEqual(index.observations_by_wave["W1"][0]["id"], "MO-1")
        self.assertIn("ses_task", index.observations_by_session)
        self.assertIn("ses_parent", index.observations_by_session)
        self.assertEqual([o["id"] for o in index.observations_by_session["ses_parent"]], ["MO-1", "MO-2"])

        self.assertEqual([c["id"] for c in index.delegation_checks_by_task["T-001"]], ["MD-1"])
        self.assertEqual([c["id"] for c in index.delegation_checks_by_wave["W1"]], ["MD-1"])
        self.assertEqual([c["id"] for c in index.delegation_checks_by_session["ses_parent"]], ["MD-1", "MD-2"])
        self.assertEqual([c["id"] for c in index.delegation_checks_by_session["ses_child"]], ["MD-1"])

        self.assertEqual([r["id"] for r in index.reviews_by_task["T-001"]], ["RV-1"])
        self.assertEqual([r["id"] for r in index.reviews_by_task["T-002"]], ["RV-2"])
        self.assertIn("RV-1", [r["id"] for r in index.reviews_by_wave["W1"]])
        self.assertIn("RV-2", [r["id"] for r in index.reviews_by_wave["W1"]])
        self.assertIn("RV-2", [r["id"] for r in index.reviews_by_wave["W2"]])
        self.assertEqual([r["id"] for r in index.reviews_by_session["ses_rev"]], ["RV-1"])

        self.assertEqual([f["id"] for f in index.findings_by_task["T-001"]], ["F-1"])
        self.assertEqual([f["id"] for f in index.findings_by_task["T-002"]], ["F-2"])
        self.assertIn("F-1", [f["id"] for f in index.findings_by_wave["W1"]])
        self.assertIn("F-2", [f["id"] for f in index.findings_by_wave["W1"]])
        self.assertIn("F-2", [f["id"] for f in index.findings_by_wave["W2"]])
        self.assertEqual([f["id"] for f in index.findings_by_session["ses_rev"]], ["F-1"])
        self.assertEqual([f["id"] for f in index.findings_by_session["ses_exec"]], ["F-2"])
        self.assertEqual(len(snapshot.findings), 2)
        self.assertEqual(snapshot.findings[0]["id"], "F-1")

        # Duplicate key derivation within one event must not duplicate it in a bucket.
        self.assertEqual(len(index.history_by_wave["W1"]), 2)
        self.assertEqual(fingerprint_tree(self.root).get(".autonomous/.lock"), None)

    def test_index_scale_builds_in_single_pass_shape(self) -> None:
        tasks = {}
        waves = {}
        for i in range(300):
            tid = f"T-{i + 1:03d}"
            wave = f"W{(i // 15) + 1:02d}"
            tasks[tid] = {"id": tid, "wave": wave, "status": "PENDING"}
            waves.setdefault(wave, {"id": wave, "status": "PENDING", "tasks": [], "depends_on": []})
            waves[wave]["tasks"].append(tid)
        history = []
        for i in range(2000):
            tid = f"T-{(i % 300) + 1:03d}"
            history.append(
                {
                    "at": f"2026-12-30T12:{(i // 60) % 60:02d}:{i % 60:02d}+00:00",
                    "event": "task_progress",
                    "details": {"task": tid, "session_id": f"ses_{i % 25}"},
                }
            )
        reviews = []
        for i in range(60):
            tid = f"T-{(i % 300) + 1:03d}"
            reviews.append(
                {
                    "id": f"RV-{i + 1}",
                    "phase": "execution",
                    "wave": f"W{(i % 20) + 1:02d}",
                    "session_id": f"ses_rev_{i}",
                    "findings": [
                        {"id": f"F-{i + 1}", "component": f"task {tid}", "severity": "Low"}
                    ],
                }
            )
        state = make_state("alpha", tasks=tasks, waves=waves, history=history, reviews=reviews)
        index = store.build_index(state)
        self.assertEqual(len(index.history_by_task), 300)
        self.assertEqual(sum(len(v) for v in index.history_by_task.values()), 2000)
        self.assertEqual(len(index.history_by_wave), 20)
        self.assertEqual(sum(len(v) for v in index.history_by_session.values()), 2000)
        self.assertEqual(len(index.reviews_by_task), 60)
        self.assertEqual(len(index.findings_by_task), 60)
        self.assertEqual(len(index.findings_by_session), 60)

    def test_list_projects_deterministic_and_isolates_degraded_projects(self) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        write_json(outside / "state.json", make_state("outside"))
        write_json(outside / "config.json", {"project_id": "outside"})

        make_project(self.root, "zeta")
        make_project(self.root, "alpha")
        beta = self.root / ".autonomous" / "projects" / "beta"
        beta.mkdir(parents=True)
        (beta / "state.json").write_text("{not valid json", encoding="utf-8")
        gamma = self.root / ".autonomous" / "projects" / "gamma"
        gamma.mkdir(parents=True)  # missing state.json
        delta = self.root / ".autonomous" / "projects" / "delta"
        delta.mkdir(parents=True)
        (delta / "state.json").symlink_to(outside / "state.json")
        eta = self.root / ".autonomous" / "projects" / "eta"
        eta.mkdir(parents=True)
        bad_state = make_state("eta")
        del bad_state["stage"]
        write_json(eta / "state.json", bad_state)
        epsilon = self.root / ".autonomous" / "projects" / "epsilon"
        epsilon.symlink_to(outside, target_is_directory=True)
        # Non-project entries and invalid ids are ignored.
        (self.root / ".autonomous" / "projects" / "README.md").write_text("ignored", encoding="utf-8")
        bad_id = self.root / ".autonomous" / "projects" / "-bad"
        bad_id.mkdir(parents=True)
        write_json(bad_id / "state.json", make_state("-bad"))

        theta = self.root / ".autonomous" / "projects" / "theta"
        theta.mkdir(parents=True)
        write_json(theta / "state.json", make_state("theta"))
        theta_state = theta / "state.json"
        non_root = hasattr(os, "geteuid") and os.geteuid() != 0
        if non_root:
            os.chmod(theta_state, 0o000)

        before = fingerprint_tree(self.root)
        try:
            entries = store.list_projects(self.dc)
            after = fingerprint_tree(self.root)
        finally:
            if non_root:
                os.chmod(theta_state, 0o600)
        self.assertEqual(before, after)

        names = [entry.project_id for entry in entries]
        expected = ["alpha", "beta", "delta", "eta", "gamma"]
        if non_root:
            expected.append("theta")
        expected.append("zeta")
        expected.sort()
        self.assertEqual(names, expected)
        self.assertEqual(names, sorted(names))
        self.assertNotIn("epsilon", names)
        self.assertNotIn("-bad", names)
        by_id = {entry.project_id: entry for entry in entries}
        self.assertFalse(by_id["alpha"].degraded)
        self.assertFalse(by_id["zeta"].degraded)
        self.assertIsNotNone(by_id["alpha"].snapshot)
        self.assertTrue(by_id["alpha"].revision.startswith("sha256:"))
        self.assertTrue(by_id["beta"].degraded)
        self.assertEqual(by_id["beta"].error_code, "corrupt_state")
        self.assertIsNone(by_id["beta"].snapshot)
        self.assertTrue(by_id["delta"].degraded)
        self.assertEqual(by_id["delta"].error_code, "symlink_rejected")
        self.assertTrue(by_id["eta"].degraded)
        self.assertEqual(by_id["eta"].error_code, "corrupt_state")
        self.assertTrue(by_id["gamma"].degraded)
        self.assertEqual(by_id["gamma"].error_code, "project_not_found")
        if non_root:
            self.assertTrue(by_id["theta"].degraded)
            self.assertEqual(by_id["theta"].error_code, "state_unreadable")
        # Symlinked project directory target is never loaded/returned.
        self.assertNotIn("outside", names)

    def test_list_projects_empty_and_safe_root_handling(self) -> None:
        before = fingerprint_tree(self.root)
        self.assertEqual(store.list_projects(self.dc), [])
        self.assertEqual(fingerprint_tree(self.root), before)

        (self.root / ".autonomous" / "projects").mkdir(parents=True)
        before = fingerprint_tree(self.root)
        self.assertEqual(store.list_projects(self.dc), [])
        self.assertEqual(fingerprint_tree(self.root), before)

        outside = self.root / "outside-projects"
        outside.mkdir()
        write_json(outside / "state.json", make_state("alpha"))
        shutil_root = self.root / "symlink-root"
        shutil_root.mkdir()
        (shutil_root / ".autonomous").mkdir()
        (shutil_root / ".autonomous" / "projects").symlink_to(outside, target_is_directory=True)
        dc = DashboardConfig(data_root=shutil_root, static_root=shutil_root / "static", port=0)
        before = fingerprint_tree(shutil_root)
        with self.assertRaises(store.StoreError) as caught:
            store.list_projects(dc)
        self.assertEqual(caught.exception.code, "unsafe_root")
        self.assertEqual(fingerprint_tree(shutil_root), before)

    def test_corrupt_config_and_missing_project_state_degrade_isolated(self) -> None:
        pdir = make_project(self.root, "alpha")
        (pdir / "config.json").write_text("{bad", encoding="utf-8")
        with self.assertRaises(store.StoreError) as caught:
            store.load_snapshot(self.dc, "alpha")
        self.assertEqual(caught.exception.code, "corrupt_config")
        entries = store.list_projects(self.dc)
        self.assertEqual(len(entries), 1)
        self.assertTrue(entries[0].degraded)
        self.assertEqual(entries[0].error_code, "corrupt_config")

        with self.assertRaises(store.StoreError) as caught:
            store.load_snapshot(self.dc, "missing")
        self.assertEqual(caught.exception.code, "project_not_found")

    def test_project_id_with_dots_and_long_max_id_loads(self) -> None:
        pid = "a" + "b" * 127
        make_project(self.root, pid)
        snapshot = store.load_snapshot(self.dc, pid)
        self.assertEqual(snapshot.project_id, pid)
        self.assertEqual([e.project_id for e in store.list_projects(self.dc)], [pid])


if __name__ == "__main__":
    unittest.main()
