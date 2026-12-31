"""Tests for Phase 2 activity pagination and allowlisted document endpoints (T-011).

Coverage:
* Canonical activity newest-first pagination over the 2000-event large fixture
  at limit 100/500, no duplicates/gaps, cursor/filter validation (400),
  payload budgets, redaction canaries, empty history and revision metadata.
* Document list/get allowlist (fixed + QUALITY + TASKS + optional
  FINAL_ACCEPTANCE), content type/revision/derived labels, traversal/encoded/
  NUL/backslash/absolute/duplicate-slash/symlink/unknown/arbitrary name
  rejection, size cap 413, permission errors, symlink-free containment,
  raw state/JSON/secret token/source never served, Markdown redaction,
  query-param rejection and read-only/no-write guarantees.
"""
from __future__ import annotations

import ast
import atexit
import hashlib
import json
import os
import shutil
import stat
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from unittest import mock

from dashboard import activity, documents, paths, redaction, store
from dashboard.config import (
    ACTIVITY_BODY_BUDGET_BYTES,
    ACTIVITY_DEFAULT_LIMIT,
    ACTIVITY_EVENT_FIELDS,
    ACTIVITY_MAX_LIMIT,
    DOCUMENT_SIZE_CAP_BYTES,
    FIXED_PROJECT_DOCUMENTS,
    DashboardConfig,
)
from dashboard.errors import DashboardError
from dashboard.tests import fixtures

FIXED_NOW = datetime(2026, 12, 30, 12, 5, 0, tzinfo=timezone.utc)

CANARY_SES = "ses_CANARY_activity_documents_123"
CANARY_PLAIN = "plain-canary-session-XYZ789"
CANARY_SOURCE = "plain-canary-source-XYZ790"
CANARY_TOKEN_HASH = "a" * 64
CANARY_TOKEN_VALUE = "b" * 64
CANARY_DOC = "CANARY-OUTSIDE-DOCUMENT"
CANARY_MARKDOWN_SES = "ses_CANARY_markdown_456"
CANARY_MARKDOWN_PLAIN = "plain-canary-md-session-111"
CANARY_MARKDOWN_SOURCE = "plain-canary-md-source-222"
CANARY_MARKDOWN_HASH = "c" * 64
CANARY_MARKDOWN_TOKEN = "tokencanaryvalue" + "9" * 40


def _remove_generated_bytecode() -> None:
    """Remove generated ``__pycache__`` directories under dashboard after the run."""
    dashboard_dir = Path(__file__).resolve().parents[1]
    for cache_dir in sorted(dashboard_dir.rglob("__pycache__"), reverse=True):
        if cache_dir.is_dir() and not cache_dir.is_symlink():
            shutil.rmtree(cache_dir, ignore_errors=True)


atexit.register(_remove_generated_bytecode)


def make_config(root: Path, clock: Any = None) -> DashboardConfig:
    return DashboardConfig(
        data_root=root,
        static_root=root / "dashboard" / "static",
        clock=clock or (lambda: FIXED_NOW),
        port=0,
    )


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def fingerprint_tree(root: Path) -> dict[str, tuple[Any, ...]]:
    result: dict[str, tuple[Any, ...]] = {}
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


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


_STATIC_FORBIDDEN_MODULES = frozenset(
    {
        "subprocess",
        "sqlite3",
        "shelve",
        "pickle",
        "tempfile",
        "shutil",
        "marshal",
        "dbm",
    }
)
_STATIC_FORBIDDEN_CALLS = frozenset(
    {
        "open",
        "os.open",
        "io.open",
        "read_text",
        "read_bytes",
        "write_text",
        "write_bytes",
        "stat",
        "os.stat",
        "lstat",
        "os.lstat",
        "Popen",
        "subprocess.Popen",
        "system",
        "os.system",
        "popen",
        "os.popen",
        "mkdir",
        "makedirs",
        "unlink",
        "remove",
        "rename",
        "rmtree",
        "dump",
        "dumps_to_file",
        "compile",
        "exec",
        "eval",
        "check_output",
    }
)
_STATIC_FORBIDDEN_ATTRS = frozenset(
    {
        "open",
        "read_text",
        "read_bytes",
        "write_text",
        "write_bytes",
        "stat",
        "lstat",
        "Popen",
        "system",
        "popen",
        "mkdir",
        "makedirs",
        "unlink",
        "remove",
        "rename",
        "rmtree",
        "check_output",
    }
)
_STATIC_FORBIDDEN_SECRET_LITERALS = (
    ".runtime-token",
    ".opencode",
    "plugin_token_sha256",
    "token_sha256",
    "runtime_token_sha256",
    ".env",
    ".netrc",
    ".npmrc",
    "secrets.yaml",
    "secrets.yml",
    "credentials.json",
    ".aws/credentials",
    ".pem",
    ".p12",
    ".pfx",
    ".jks",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    "id_dsa",
    "OPENCODE_SESSION_ID",
    "ORCHESTRATION_PLUGIN_TOKEN",
    "os.environ",
)


def _call_name(func: ast.AST) -> str:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        if isinstance(func.value, ast.Name):
            return f"{func.value.id}.{func.attr}"
        return func.attr
    return ""


def assert_static_module_safety(test: unittest.TestCase, module: Any) -> None:
    """Assert a production module performs no direct I/O/write/process calls or secret reads.

    The check is read-only (AST parsing of the module source) and runs against
    ``activity.py`` and ``documents.py``.  Only explicitly audited ``paths``
    helpers are permitted, and only as module-qualified ``paths.<helper>`` calls.
    """
    module_path = Path(module.__file__)
    source = module_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(module_path))

    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    test.assertEqual(
        imported & _STATIC_FORBIDDEN_MODULES,
        set(),
        f"{module_path.name} imports forbidden modules: {sorted(imported & _STATIC_FORBIDDEN_MODULES)}",
    )

    audited_path_helpers = set(getattr(paths, "__all__", ()))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        # Explicitly audited paths helpers are allowed only as
        # module-qualified ``paths.<helper>`` calls.
        if (
            isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "paths"
            and node.func.attr in audited_path_helpers
        ):
            continue
        name = _call_name(node.func)
        test.assertNotIn(
            name,
            _STATIC_FORBIDDEN_CALLS,
            f"{module_path.name}:{node.lineno} forbidden call {name!r}",
        )
        if isinstance(node.func, ast.Attribute):
            test.assertNotIn(
                node.func.attr,
                _STATIC_FORBIDDEN_ATTRS,
                f"{module_path.name}:{node.lineno} forbidden attribute call .{node.func.attr}",
            )

    docstring_constants: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(
            node,
            (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef),
        ):
            body = getattr(node, "body", [])
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                docstring_constants.add(id(body[0].value))
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstring_constants
        ):
            for literal in _STATIC_FORBIDDEN_SECRET_LITERALS:
                test.assertNotIn(
                    literal,
                    node.value,
                    f"{module_path.name}:{node.lineno} token/secret path literal {literal!r}",
                )


def make_small_project_without_documents(root: Path, project_id: str = "bare-project") -> Path:
    """Create a valid minimal project that has no allowlisted Markdown documents."""
    pdir = root / ".autonomous" / "projects" / project_id
    pdir.mkdir(parents=True, exist_ok=True)
    (root / ".autonomous").mkdir(parents=True, exist_ok=True)
    state = {
        "schema_version": 1,
        "project_id": project_id,
        "stage": "DISCOVERY",
        "current_wave": None,
        "wave_order": [],
        "tasks": {},
        "waves": {},
        "reviews": [],
        "history": [],
        "project": {"model_lock": {"model_id": "provider/model#default", "version": 1}},
    }
    write_json(pdir / "state.json", state)
    write_json(pdir / "config.json", {"project_id": project_id})
    return pdir


class ActivityLargeFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name)
        cls.info = fixtures.build_large_root(cls.root)
        cls.cfg = make_config(cls.root)
        cls.history = cls.info.state["history"]
        cls.snapshot = store.load_snapshot(cls.cfg, cls.info.project_id)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_2000_event_default_limit_and_limit_100_and_500_structure(self) -> None:
        pid = self.info.project_id
        self.assertEqual(len(self.history), 2000)
        self.assertEqual(ACTIVITY_DEFAULT_LIMIT, 100)
        self.assertEqual(ACTIVITY_MAX_LIMIT, 500)

        default = activity.build_activity_data(self.cfg, pid)
        self.assertEqual(
            set(default),
            {
                "project_id",
                "events",
                "count",
                "limit",
                "before",
                "next_before",
                "has_more",
                "total_history",
                "order",
            },
        )
        self.assertEqual(default["project_id"], pid)
        self.assertEqual(default["limit"], 100)
        self.assertEqual(default["count"], 100)
        self.assertEqual(default["total_history"], 2000)
        self.assertEqual(default["order"], "newest_first")
        self.assertIsNone(default["before"])
        self.assertTrue(default["has_more"])
        self.assertEqual(default["next_before"], "h:1900")
        self.assertEqual([e["ordinal"] for e in default["events"]], list(range(1999, 1899, -1)))
        for event in default["events"]:
            self.assertEqual(tuple(event.keys()), ACTIVITY_EVENT_FIELDS)
            self.assertEqual(event["cursor"], f"h:{event['ordinal']}")
            source = self.history[event["ordinal"]]
            self.assertEqual(event["event"], source["event"])
            self.assertEqual(event["at"], source["at"])
            self.assertEqual(event["details"], redaction.redact(source["details"], data_root=self.root))

        page100 = activity.build_activity_data(self.cfg, pid, limit=100, before="h:1900")
        self.assertEqual(page100["limit"], 100)
        self.assertEqual(page100["before"], "h:1900")
        self.assertEqual(
            [e["ordinal"] for e in page100["events"]],
            list(range(1899, 1799, -1)),
        )
        self.assertEqual(page100["next_before"], "h:1800")
        self.assertTrue(page100["has_more"])

        page500 = activity.build_activity_data(self.cfg, pid, limit=500)
        self.assertEqual(page500["limit"], 500)
        self.assertEqual(page500["count"], 500)
        self.assertEqual(
            [e["ordinal"] for e in page500["events"]],
            list(range(1999, 1499, -1)),
        )
        self.assertEqual(page500["next_before"], "h:1500")
        self.assertTrue(page500["has_more"])

        # Payload ceilings on the 2000-event fixture (canonical JSON envelope data).
        body100 = canonical_json_bytes(default)
        body500 = canonical_json_bytes(page500)
        self.assertLessEqual(len(body100), ACTIVITY_BODY_BUDGET_BYTES[100])
        self.assertLessEqual(len(body500), ACTIVITY_BODY_BUDGET_BYTES[500])
        self.assertLessEqual(len(body100), 256 * 1024)
        self.assertLessEqual(len(body500), 512 * 1024)

        response = activity.build_activity_response(self.cfg, pid, limit=100)
        self.assertEqual(set(response), {"ok", "data", "error", "generated_at", "revision"})
        self.assertTrue(response["ok"])
        self.assertIsNone(response["error"])
        self.assertEqual(response["revision"], self.snapshot.revision)
        self.assertEqual(response["generated_at"], "2026-12-30T12:05:00+00:00")
        self.assertEqual(response["data"], default)

        serialized = json.dumps(default)
        for forbidden in (
            "schema_version",
            "source_session_id",
            "orchestrator_sessions",
            "plugin_token_sha256",
            ".runtime-token",
            str(self.root),
        ):
            self.assertNotIn(forbidden, serialized)

    def test_cursor_pagination_limit_500_has_no_duplicates_or_gaps(self) -> None:
        pid = self.info.project_id
        seen: list[int] = []
        cursor: str | None = None
        pages = 0
        while True:
            kwargs: dict[str, Any] = {"limit": 500}
            if cursor is not None:
                kwargs["before"] = cursor
            data = activity.build_activity_data(self.cfg, pid, **kwargs)
            self.assertLessEqual(data["count"], 500)
            self.assertEqual(data["count"], len(data["events"]))
            ordinals = [e["ordinal"] for e in data["events"]]
            self.assertEqual(ordinals, sorted(ordinals, reverse=True))
            seen.extend(ordinals)
            pages += 1
            if not data["has_more"]:
                self.assertIsNone(data["next_before"])
                break
            self.assertIsNotNone(data["next_before"])
            self.assertEqual(data["next_before"], data["events"][-1]["cursor"])
            cursor = data["next_before"]
            self.assertLess(pages, 10)
        self.assertEqual(pages, 4)
        self.assertEqual(seen, list(range(1999, -1, -1)))
        self.assertEqual(len(seen), len(set(seen)))
        self.assertEqual(len(seen), 2000)

        # Type filter with pagination also produces every matching ordinal once.
        expected = [
            index
            for index in range(len(self.history) - 1, -1, -1)
            if self.history[index].get("event") == "task_progress"
        ]
        self.assertGreater(len(expected), 100)
        filtered_seen: list[int] = []
        cursor = None
        pages = 0
        while True:
            kwargs = {"limit": 100, "type": "task_progress"}
            if cursor is not None:
                kwargs["before"] = cursor
            data = activity.build_activity_data(self.cfg, pid, **kwargs)
            self.assertEqual(data["total_history"], 2000)
            self.assertTrue(all(e["event"] == "task_progress" for e in data["events"]))
            filtered_seen.extend(e["ordinal"] for e in data["events"])
            pages += 1
            if not data["has_more"]:
                break
            cursor = data["next_before"]
            self.assertLess(pages, 50)
        self.assertEqual(filtered_seen, expected)
        self.assertEqual(len(filtered_seen), len(set(filtered_seen)))

    def test_before_edge_cursors(self) -> None:
        pid = self.info.project_id
        before_zero = activity.build_activity_data(self.cfg, pid, before="h:0")
        self.assertEqual(before_zero["events"], [])
        self.assertEqual(before_zero["count"], 0)
        self.assertFalse(before_zero["has_more"])
        self.assertIsNone(before_zero["next_before"])
        self.assertEqual(before_zero["before"], "h:0")
        self.assertEqual(before_zero["total_history"], 2000)

        before_end = activity.build_activity_data(self.cfg, pid, before="h:2000", limit=1)
        self.assertEqual(before_end["events"][0]["ordinal"], 1999)
        self.assertEqual(before_end["next_before"], "h:1999")

        before_one = activity.build_activity_data(self.cfg, pid, before="h:1", limit=10)
        self.assertEqual([e["ordinal"] for e in before_one["events"]], [0])
        self.assertFalse(before_one["has_more"])
        self.assertIsNone(before_one["next_before"])


class ActivityValidationAndRedactionTests(unittest.TestCase):
    def test_invalid_limit_type_before_and_unknown_duplicate_params_400(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            pid = info.project_id
            total = len(info.state["history"])
            revision = store.load_snapshot(cfg, pid).revision

            invalid_limits = ("", "0", "-1", "+1", "1.0", " 5", "5 ", "abc", "501", "1e2", "1_0")
            for value in invalid_limits:
                with self.subTest(limit=value):
                    with self.assertRaises(DashboardError) as caught:
                        activity.build_activity_data(cfg, pid, query={"limit": value})
                    exc = caught.exception
                    self.assertEqual(exc.code, "invalid_filter")
                    self.assertEqual(exc.status, 400)
                    self.assertEqual(exc.revision, revision)
                    envelope = exc.to_envelope(data_root=root, clock=lambda: FIXED_NOW)
                    self.assertEqual(envelope["error"]["code"], "invalid_filter")
                    self.assertEqual(envelope["error"]["details"]["field"], "limit")
                    self.assertEqual(envelope["revision"], revision)
                    self.assertNotIn(str(root), json.dumps(envelope))

            for value in ("", "Task", "task.progress", "1task", "task space", "a" * 65):
                with self.subTest(type=value):
                    with self.assertRaises(DashboardError) as caught:
                        activity.build_activity_data(cfg, pid, query={"type": value})
                    self.assertEqual(caught.exception.code, "invalid_filter")
                    self.assertEqual(caught.exception.status, 400)

            invalid_cursors = (
                "",
                "5",
                "h:",
                "h:-1",
                "h:+1",
                "h:1.5",
                "h:abc",
                "h: 5",
                "H:5",
                f"h:{total + 1}",
                "h:999999999999999999999",
            )
            for value in invalid_cursors:
                with self.subTest(before=value):
                    with self.assertRaises(DashboardError) as caught:
                        activity.build_activity_data(cfg, pid, query={"before": value})
                    self.assertEqual(caught.exception.code, "invalid_cursor")
                    self.assertEqual(caught.exception.status, 400)
                    self.assertEqual(caught.exception.revision, revision)

            with self.assertRaises(DashboardError) as caught:
                activity.build_activity_data(cfg, pid, query={"bogus": "1"})
            self.assertEqual(caught.exception.code, "invalid_request")
            self.assertEqual(caught.exception.status, 400)

            duplicate_sources = (
                [("limit", "1"), ("limit", "2")],
                [("before", "h:10"), ("before", "h:20")],
                [("type", "task_assigned"), ("type", "task_progress")],
                {"limit": ["1", "2"]},
            )
            for source in duplicate_sources:
                with self.subTest(source=source):
                    with self.assertRaises(DashboardError) as caught:
                        activity.build_activity_data(cfg, pid, query_params=source)
                    self.assertEqual(caught.exception.code, "invalid_request")
                    self.assertEqual(caught.exception.status, 400)

            # Valid raw query string and explicit keyword forms.
            raw = activity.build_activity_data(
                cfg,
                pid,
                query="limit=5&before=h:100&type=task_progress",
            )
            self.assertLessEqual(raw["count"], 5)
            self.assertEqual(raw["limit"], 5)
            self.assertEqual(raw["before"], "h:100")
            self.assertTrue(all(e["event"] == "task_progress" for e in raw["events"]))
            kw = activity.build_activity_data(cfg, pid, limit=2, before="h:10", type="task_progress")
            self.assertEqual(kw["limit"], 2)
            self.assertEqual(kw["before"], "h:10")
            self.assertLessEqual(kw["count"], 2)

    def test_redaction_canaries_in_details_and_non_object_details(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            pid = info.project_id
            state_path = root / ".autonomous/projects" / pid / "state.json"
            state = read_json(state_path)
            dirty_note = (
                f"canary {CANARY_SES} session={CANARY_PLAIN} "
                f"{root}/.autonomous/projects/{pid}/state.json "
                f".opencode/plugins/.runtime-token token_sha256={CANARY_TOKEN_HASH} "
                f"token={CANARY_TOKEN_VALUE}"
            )
            state["history"].extend(
                [
                    {
                        "at": "2026-12-30T12:04:00+00:00",
                        "event": "canary_event",
                        "details": {
                            "session_id": CANARY_SES,
                            "session": CANARY_PLAIN,
                            "source_session_id": CANARY_SOURCE,
                            "parent_session_extra": CANARY_PLAIN,
                            "token_path": f"{root}/.opencode/plugins/.runtime-token",
                            "plugin_token_sha256": CANARY_TOKEN_HASH,
                            "token": CANARY_TOKEN_VALUE,
                            "note": dirty_note,
                            "nested": {"child_session": CANARY_SES, "safe": "value"},
                        },
                    },
                    {
                        "at": "2026-12-30T12:04:01+00:00",
                        "event": "non_object_details",
                        "details": "not-an-object",
                    },
                ]
            )
            write_json(state_path, state)

            data = activity.build_activity_data(cfg, pid, limit=10)
            self.assertEqual(data["events"][0]["event"], "non_object_details")
            self.assertEqual(data["events"][0]["details"], {})
            canary_event = data["events"][1]
            self.assertEqual(canary_event["event"], "canary_event")
            details = canary_event["details"]
            self.assertEqual(details["session_id"], "ses_<redacted>")
            self.assertEqual(details["session"], "<redacted-session>")
            self.assertEqual(details["source_session_id"], "<redacted-session>")
            self.assertEqual(details["parent_session_extra"], "<redacted-session>")
            self.assertEqual(details["nested"]["child_session"], "ses_<redacted>")
            self.assertNotIn("token_path", details)
            self.assertNotIn("plugin_token_sha256", details)
            self.assertNotIn("token", details)
            serialized = json.dumps(data, ensure_ascii=False)
            for forbidden in (
                CANARY_SES,
                CANARY_PLAIN,
                CANARY_SOURCE,
                CANARY_TOKEN_HASH,
                CANARY_TOKEN_VALUE,
                ".runtime-token",
                str(root),
            ):
                self.assertNotIn(forbidden, serialized)
            self.assertIn("ses_<redacted>", serialized)
            self.assertIn("<redacted-session>", serialized)
            self.assertIn("<token-path>", serialized)
            self.assertIn("<redacted-token>", serialized)
            self.assertIn("<path>", serialized)

    def test_empty_history_returns_empty_ok_payload_and_revision(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "empty-history")
            cfg = make_config(root)
            pid = info.project_id
            data = activity.build_activity_data(cfg, pid)
            self.assertEqual(
                data,
                {
                    "project_id": pid,
                    "events": [],
                    "count": 0,
                    "limit": 100,
                    "before": None,
                    "next_before": None,
                    "has_more": False,
                    "total_history": 0,
                    "order": "newest_first",
                },
            )
            response = activity.build_activity_response(cfg, pid)
            self.assertTrue(response["ok"])
            self.assertEqual(response["revision"], store.load_snapshot(cfg, pid).revision)
            self.assertEqual(response["data"], data)
            self.assertEqual(
                activity.build_activity_data(cfg, pid, before="h:0")["events"],
                [],
            )
            with self.assertRaises(DashboardError) as caught:
                activity.build_activity_data(cfg, pid, before="h:1")
            self.assertEqual(caught.exception.code, "invalid_cursor")
            self.assertEqual(caught.exception.status, 400)

    def test_activity_revision_changes_with_state_and_no_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            pid = info.project_id
            before = fingerprint_tree(root)
            first = activity.build_activity_response(cfg, pid, limit=5)
            second = activity.build_activity_response(cfg, pid, limit=5)
            self.assertEqual(first["revision"], second["revision"])
            self.assertEqual(fingerprint_tree(root), before)

            state_path = root / ".autonomous/projects" / pid / "state.json"
            state = read_json(state_path)
            state["history"].append(
                {
                    "at": "2026-12-30T12:04:59+00:00",
                    "event": "task_progress",
                    "details": {"task": "T-001", "step": 99},
                }
            )
            write_json(state_path, state)
            third = activity.build_activity_response(cfg, pid, limit=5)
            self.assertNotEqual(third["revision"], first["revision"])
            self.assertEqual(third["data"]["events"][0]["event"], "task_progress")

    def test_activity_never_spawns_engine_or_uses_unowned_io(self) -> None:
        assert_static_module_safety(self, activity)


class DocumentsHealthyFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name)
        cls.info = fixtures.build_healthy_root(cls.root)
        cls.cfg = make_config(cls.root)
        cls.pid = cls.info.project_id
        cls.project_dir = cls.info.project_dir
        cls.snapshot = store.load_snapshot(cls.cfg, cls.pid)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_documents_list_allowlist_entries_metadata_and_revision(self) -> None:
        response = documents.build_documents_response(self.cfg, self.pid)
        self.assertEqual(set(response), {"ok", "data", "error", "generated_at", "revision"})
        self.assertTrue(response["ok"])
        self.assertIsNone(response["error"])
        self.assertEqual(response["revision"], self.snapshot.revision)
        self.assertEqual(response["generated_at"], "2026-12-30T12:05:00+00:00")
        data = response["data"]
        self.assertEqual(
            set(data),
            {"project_id", "documents", "count", "empty", "empty_message"},
        )
        self.assertEqual(data["project_id"], self.pid)
        self.assertFalse(data["empty"])
        self.assertIsNone(data["empty_message"])
        self.assertEqual(data["count"], len(data["documents"]))
        doc_ids = [entry["doc_id"] for entry in data["documents"]]
        self.assertEqual(doc_ids, sorted(doc_ids))
        self.assertEqual(len(doc_ids), len(set(doc_ids)))

        for fixed in (
            "IDEA.md",
            "REQUIREMENTS.md",
            "ASSUMPTIONS.md",
            "ARCHITECTURE.md",
            "PLAN.md",
            "WAVES.md",
            "EXECUTION_DAG.md",
            "STATE.md",
            "RECOVERY.md",
            "DECISIONS.md",
            "REVIEWS/index.md",
            "QUALITY/testing.md",
        ):
            self.assertIn(fixed, doc_ids)
        self.assertNotIn("state.json", doc_ids)
        self.assertFalse(any(doc.endswith(".json") for doc in doc_ids))
        self.assertFalse(any(doc.startswith("RESULTS/") for doc in doc_ids))
        self.assertFalse(any(doc.startswith("REVIEWS/") and doc != "REVIEWS/index.md" for doc in doc_ids))
        self.assertTrue(any(doc.startswith("TASKS/") and doc.endswith(".md") for doc in doc_ids))

        for entry in data["documents"]:
            self.assertEqual(
                set(entry),
                {"doc_id", "content_type", "size_bytes", "sha256", "derived", "authoritative"},
            )
            self.assertEqual(entry["content_type"], "text/markdown; charset=utf-8")
            self.assertTrue(entry["derived"])
            self.assertFalse(entry["authoritative"])
            # Every listed id is on the canonical allowlist.
            self.assertEqual(paths.canonical_document_id(entry["doc_id"]), entry["doc_id"])
            raw = (self.project_dir / entry["doc_id"]).read_bytes()
            self.assertEqual(entry["size_bytes"], len(raw))
            self.assertEqual(entry["sha256"], hashlib.sha256(raw).hexdigest())
            self.assertRegex(entry["sha256"], r"^[0-9a-f]{64}$")

        # Every listed dynamic TASKS id is a canonical task id from state.tasks.
        for doc_id in doc_ids:
            if doc_id.startswith("TASKS/"):
                task_id = doc_id[len("TASKS/") : -len(".md")]
                self.assertIn(task_id, self.info.state["tasks"])

        serialized = json.dumps(data)
        for forbidden in (str(self.root), self.info.token, self.info.token_sha256, "plugin_token_sha256", "state.json"):
            self.assertNotIn(forbidden, serialized)

    def test_all_listed_documents_serve_with_content_type_derived_label_and_digest(self) -> None:
        listed = documents.build_documents_data(self.cfg, self.pid)["documents"]
        self.assertGreater(len(listed), 10)
        for entry in listed:
            doc_id = entry["doc_id"]
            with self.subTest(doc_id=doc_id):
                data = documents.build_document_data(self.cfg, self.pid, doc_id)
                self.assertEqual(
                    set(data),
                    {
                        "project_id",
                        "doc_id",
                        "content_type",
                        "content",
                        "size_bytes",
                        "sha256",
                        "derived",
                        "authoritative",
                        "derived_label",
                    },
                )
                self.assertEqual(data["project_id"], self.pid)
                self.assertEqual(data["doc_id"], doc_id)
                self.assertEqual(data["content_type"], "text/markdown; charset=utf-8")
                self.assertTrue(data["derived"])
                self.assertFalse(data["authoritative"])
                self.assertEqual(data["derived_label"], documents.DERIVED_LABEL)
                raw = (self.project_dir / doc_id).read_bytes()
                self.assertEqual(data["sha256"], hashlib.sha256(raw).hexdigest())
                self.assertEqual(data["size_bytes"], len(raw))
                self.assertEqual(
                    data["content"],
                    redaction.redact_markdown(raw.decode("utf-8"), data_root=self.root),
                )
                response = documents.build_document_response(self.cfg, self.pid, doc_id)
                self.assertTrue(response["ok"])
                self.assertEqual(response["revision"], self.snapshot.revision)
                self.assertEqual(response["data"], data)

    def test_missing_optional_and_task_documents_404(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            pid = info.project_id
            with self.assertRaises(DashboardError) as caught:
                documents.build_document_data(cfg, pid, "FINAL_ACCEPTANCE.md")
            self.assertEqual(caught.exception.code, "document_not_found")
            self.assertEqual(caught.exception.status, 404)
            self.assertNotIn(str(root), caught.exception.message)

            with self.assertRaises(DashboardError) as caught:
                documents.build_document_data(cfg, pid, "TASKS/T-9999.md")
            self.assertEqual(caught.exception.code, "document_not_found")
            self.assertEqual(caught.exception.status, 404)

            # Optional FINAL_ACCEPTANCE.md is served once present.
            path = info.project_dir / "FINAL_ACCEPTANCE.md"
            path.write_text("# Final acceptance\n\nAccepted.\n", encoding="utf-8")
            listed = documents.build_documents_data(cfg, pid)
            doc_ids = [entry["doc_id"] for entry in listed["documents"]]
            self.assertIn("FINAL_ACCEPTANCE.md", doc_ids)
            data = documents.build_document_data(cfg, pid, "FINAL_ACCEPTANCE.md")
            self.assertEqual(data["content"], "# Final acceptance\n\nAccepted.\n")
            self.assertIn("FINAL_ACCEPTANCE.md", FIXED_PROJECT_DOCUMENTS)

    def test_empty_documents_project_and_read_only_no_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_small_project_without_documents(root)
            cfg = make_config(root)
            before = fingerprint_tree(root)
            data = documents.build_documents_data(cfg, "bare-project")
            self.assertEqual(
                data,
                {
                    "project_id": "bare-project",
                    "documents": [],
                    "count": 0,
                    "empty": True,
                    "empty_message": "No allowlisted documents exist for this project.",
                },
            )
            response = documents.build_documents_response(cfg, "bare-project")
            self.assertTrue(response["ok"])
            self.assertEqual(response["data"], data)
            with self.assertRaises(DashboardError) as caught:
                documents.build_document_data(cfg, "bare-project", "IDEA.md")
            self.assertEqual(caught.exception.code, "document_not_found")
            self.assertEqual(caught.exception.status, 404)
            self.assertEqual(fingerprint_tree(root), before)

    def test_list_and_get_do_not_write_repository_tree(self) -> None:
        before = fingerprint_tree(self.root)
        documents.build_documents_response(self.cfg, self.pid)
        documents.build_document_response(self.cfg, self.pid, "IDEA.md")
        activity.build_activity_response(self.cfg, self.pid, limit=1)
        self.assertEqual(fingerprint_tree(self.root), before)
        self.assertFalse((self.root / "dashboard").exists())


class DocumentsValidationAndHardeningTests(unittest.TestCase):
    def test_traversal_encoded_nul_backslash_absolute_duplicate_and_unknown_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            pid = info.project_id
            snapshot = store.load_snapshot(cfg, pid)
            expected_codes = {
                "../state.json": "path_traversal",
                "TASKS/../state.json": "path_traversal",
                "TASKS/../../state.json": "path_traversal",
                "..": "path_traversal",
                "./IDEA.md": "path_traversal",
                "IDEA.md/": "path_traversal",
                "/IDEA.md": "path_traversal",
                "/etc/passwd": "path_traversal",
                "C:/Windows/state.json": "path_traversal",
                "IDEA%2emd": "encoded_path",
                "%2e%2e%2fstate.json": "encoded_path",
                "QUALITY%2fnotes.md": "encoded_path",
                "IDEA.md\x00": "nul_byte",
                "TASKS/T-001.md\x00": "nul_byte",
                "TASKS\\T-001.md": "backslash_path",
                "REVIEWS\\index.md": "backslash_path",
                "TASKS//T-001.md": "duplicate_slash",
                "REVIEWS//index.md": "duplicate_slash",
                "QUALITY//x.md": "duplicate_slash",
                "state.json": "document_not_allowed",
                "config.json": "document_not_allowed",
                "RESULTS/T-001-attempt-1-agent.json": "document_not_allowed",
                "PLANNING/plan-v1.json": "document_not_allowed",
                "REVIEWS/planning/architecture-review.json": "document_not_allowed",
                "REVIEWS/execution/code-review.json": "document_not_allowed",
                "QUALITY/x.txt": "document_not_allowed",
                "QUALITY/sub/x.md": "document_not_allowed",
                "QUALITY/.hidden.md": "document_not_allowed",
                "TASKS/T.001.md": "document_not_allowed",
                "TASKS/not a task.md": "document_not_allowed",
                "TASKS/T-001/extra.md": "document_not_allowed",
                "TASKS/.hidden.md": "document_not_allowed",
                "TASKS/notes.txt": "document_not_allowed",
                "orchestration/orchctl.py": "document_not_allowed",
                "source.py": "document_not_allowed",
                "README.txt": "document_not_allowed",
                ".env": "secret_path_rejected",
                ".env.local": "secret_path_rejected",
                ".opencode/plugins/.runtime-token": "secret_path_rejected",
                ".opencode/agents/backend-engineer.md": "document_not_allowed",
                "secrets.yaml": "secret_path_rejected",
                "id_rsa": "secret_path_rejected",
            }
            for doc_id, code in expected_codes.items():
                with self.subTest(doc_id=doc_id):
                    with self.assertRaises(DashboardError) as caught:
                        documents.build_document_data(cfg, pid, doc_id)
                    exc = caught.exception
                    self.assertEqual(exc.code, code)
                    self.assertEqual(exc.status, 400)
                    self.assertIsNone(exc.revision)
                    envelope = exc.to_envelope(data_root=root, clock=lambda: FIXED_NOW)
                    self.assertFalse(envelope["ok"])
                    self.assertIsNone(envelope["data"])
                    self.assertEqual(envelope["error"]["code"], code)
                    serialized = json.dumps(envelope)
                    self.assertNotIn(str(root), serialized)
                    self.assertNotIn("Traceback", serialized)

            # Non-string and empty ids are invalid document ids.
            for doc_id in ("", None, 123):
                with self.subTest(doc_id=doc_id):
                    with self.assertRaises(DashboardError) as caught:
                        documents.build_document_data(cfg, pid, doc_id)  # type: ignore[arg-type]
                    self.assertEqual(caught.exception.code, "invalid_document_id")
                    self.assertEqual(caught.exception.status, 400)
            self.assertEqual(snapshot.project_id, pid)

    def test_symlink_document_directory_and_project_rejected_or_excluded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            pid = info.project_id
            outside = root / "outside-IDEA.md"
            outside.write_text(f"# Outside\n\n{CANARY_DOC}\n", encoding="utf-8")
            idea = info.project_dir / "IDEA.md"
            idea.unlink()
            idea.symlink_to(outside)

            with self.assertRaises(DashboardError) as caught:
                documents.build_document_data(cfg, pid, "IDEA.md")
            self.assertEqual(caught.exception.code, "symlink_rejected")
            self.assertEqual(caught.exception.status, 400)
            self.assertNotIn(CANARY_DOC, json.dumps(caught.exception.to_envelope(data_root=root)))

            listed = documents.build_documents_data(cfg, pid)
            listed_ids = [entry["doc_id"] for entry in listed["documents"]]
            self.assertNotIn("IDEA.md", listed_ids)
            self.assertNotIn(CANARY_DOC, json.dumps(listed))

            # Symlinked QUALITY directory and symlinked TASKS file are not followed.
            qdir = info.project_dir / "QUALITY"
            outside_q = root / "outside-quality"
            outside_q.mkdir()
            (outside_q / "evil.md").write_text("# Evil\n\nCANARY-EVIL\n", encoding="utf-8")
            for child in qdir.iterdir():
                child.unlink()
            qdir.rmdir()
            qdir.symlink_to(outside_q, target_is_directory=True)
            listed2 = documents.build_documents_data(cfg, pid)
            self.assertFalse(any(d["doc_id"].startswith("QUALITY/") for d in listed2["documents"]))
            with self.assertRaises(DashboardError) as caught:
                documents.build_document_data(cfg, pid, "QUALITY/evil.md")
            self.assertEqual(caught.exception.code, "symlink_rejected")
            self.assertEqual(caught.exception.status, 400)

            first_task_id = sorted(info.state["tasks"])[0]
            task_doc = info.project_dir / "TASKS" / f"{first_task_id}.md"
            if task_doc.exists() or task_doc.is_symlink():
                task_doc.unlink()
            outside_task = root / "outside-task.md"
            outside_task.write_text("# Outside task\n\nCANARY-OUTSIDE-TASK\n", encoding="utf-8")
            task_doc.symlink_to(outside_task)
            with self.assertRaises(DashboardError) as caught:
                documents.build_document_data(cfg, pid, f"TASKS/{first_task_id}.md")
            self.assertEqual(caught.exception.code, "symlink_rejected")
            self.assertEqual(caught.exception.status, 400)
            listed3 = documents.build_documents_data(cfg, pid)
            self.assertNotIn(f"TASKS/{first_task_id}.md", [d["doc_id"] for d in listed3["documents"]])

            # Symlinked project directory -> 404 project_not_found, no outside content.
            outside_project = root / "outside-project"
            outside_project.mkdir()
            write_json(
                outside_project / "state.json",
                {
                    "schema_version": 1,
                    "project_id": "linked-project",
                    "stage": "DISCOVERY",
                    "tasks": {},
                    "waves": {},
                    "history": [],
                    "reviews": [],
                },
            )
            (outside_project / "IDEA.md").write_text("CANARY-LINKED-PROJECT", encoding="utf-8")
            linked_pid = "linked-project"
            linked_dir = root / ".autonomous/projects" / linked_pid
            if linked_dir.exists() or linked_dir.is_symlink():
                linked_dir.unlink()
            linked_dir.symlink_to(outside_project, target_is_directory=True)
            for call in (
                lambda: documents.build_documents_data(cfg, linked_pid),
                lambda: documents.build_document_data(cfg, linked_pid, "IDEA.md"),
            ):
                with self.assertRaises(DashboardError) as caught:
                    call()
                self.assertEqual(caught.exception.code, "project_not_found")
                self.assertEqual(caught.exception.status, 404)
                self.assertNotIn("CANARY-LINKED-PROJECT", json.dumps(caught.exception.to_envelope(data_root=root)))

    def test_unknown_and_symlinked_project_and_corrupt_state_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            pid = info.project_id
            with self.assertRaises(DashboardError) as caught:
                documents.build_documents_data(cfg, "missing-project")
            self.assertEqual(caught.exception.code, "project_not_found")
            self.assertEqual(caught.exception.status, 404)
            with self.assertRaises(DashboardError) as caught:
                documents.build_document_data(cfg, "../escape", "IDEA.md")
            self.assertIn(caught.exception.code, {"project_not_found", "path_traversal"})
            self.assertIn(caught.exception.status, {400, 404})
            with self.assertRaises(DashboardError) as caught:
                documents.build_document_data(cfg, "secrets.yaml", "IDEA.md")
            self.assertEqual(caught.exception.code, "secret_path_rejected")
            self.assertEqual(caught.exception.status, 400)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "corrupt-state")
            cfg = make_config(root)
            with self.assertRaises(DashboardError) as caught:
                documents.build_documents_data(cfg, info.project_id)
            self.assertEqual(caught.exception.code, "corrupt_state")
            self.assertEqual(caught.exception.status, 503)
            self.assertNotIn(str(root), json.dumps(caught.exception.to_envelope(data_root=root)))

    def test_document_size_cap_413_and_sanitized_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            pid = info.project_id
            oversized = info.project_dir / "IDEA.md"
            oversized.write_bytes(b"a" * (DOCUMENT_SIZE_CAP_BYTES + 1))
            with self.assertRaises(DashboardError) as caught:
                documents.build_document_data(cfg, pid, "IDEA.md")
            exc = caught.exception
            self.assertEqual(exc.code, "payload_too_large")
            self.assertEqual(exc.status, 413)
            envelope = exc.to_envelope(data_root=root, clock=lambda: FIXED_NOW)
            self.assertEqual(envelope["error"]["code"], "payload_too_large")
            self.assertNotIn("a" * 1000, json.dumps(envelope))
            self.assertNotIn(str(root), json.dumps(envelope))
            self.assertNotIn("Traceback", json.dumps(envelope))

    def test_invalid_utf8_document_is_sanitized_unreadable_503_without_partial_content(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            pid = info.project_id
            revision = store.load_snapshot(cfg, pid).revision
            doc = info.project_dir / "IDEA.md"
            partial_canary = "PARTIAL-CONTENT-CANARY-UTF8"
            raw = (
                b"# x\n"
                + partial_canary.encode("utf-8")
                + b"\n\xff\xfe\n"
                + str(root).encode("utf-8")
                + b"/.autonomous/projects/"
                + pid.encode("utf-8")
                + b"/state.json\n"
            )
            doc.write_bytes(raw)
            before = fingerprint_tree(root)

            calls = {
                "build_document_data": lambda: documents.build_document_data(
                    cfg, pid, "IDEA.md"
                ),
                "build_document_response": lambda: documents.build_document_response(
                    cfg, pid, "IDEA.md"
                ),
            }
            for name, call in calls.items():
                with self.subTest(call=name):
                    with self.assertRaises(DashboardError) as caught:
                        call()
                    exc = caught.exception
                    self.assertEqual(exc.code, "unreadable")
                    self.assertEqual(exc.status, 503)
                    self.assertEqual(exc.message, "document is not valid UTF-8")
                    self.assertEqual(exc.revision, revision)
                    envelope = exc.to_envelope(data_root=root, clock=lambda: FIXED_NOW)
                    self.assertEqual(
                        set(envelope),
                        {"ok", "data", "error", "generated_at", "revision"},
                    )
                    self.assertFalse(envelope["ok"])
                    self.assertIsNone(envelope["data"])
                    self.assertEqual(envelope["error"]["code"], "unreadable")
                    self.assertEqual(
                        envelope["error"]["message"],
                        "document is not valid UTF-8",
                    )
                    self.assertEqual(envelope["revision"], revision)
                    serialized = json.dumps(envelope, ensure_ascii=False)
                    for forbidden in (
                        str(root),
                        str(doc),
                        "IDEA.md",
                        "state.json",
                        partial_canary,
                        "# x",
                        "Traceback",
                        "UnicodeDecodeError",
                        "\\xff",
                        "\\xfe",
                        "\\u00ff",
                        "\\u00fe",
                        "\xff",
                        "\xfe",
                        "content",
                    ):
                        self.assertNotIn(forbidden, serialized)
                    for forbidden in (
                        str(root),
                        str(doc),
                        partial_canary,
                        "# x",
                        "Traceback",
                        "UnicodeDecodeError",
                        "\\xff",
                    ):
                        self.assertNotIn(forbidden, str(exc))
            self.assertEqual(fingerprint_tree(root), before)

    def test_permission_denied_document_is_structured_sanitized_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            pid = info.project_id
            doc = info.project_dir / "IDEA.md"
            non_root = hasattr(os, "geteuid") and os.geteuid() != 0
            if non_root:
                os.chmod(doc, 0o000)
                try:
                    with self.assertRaises(DashboardError) as caught:
                        documents.build_document_data(cfg, pid, "IDEA.md")
                finally:
                    os.chmod(doc, 0o600)
                exc = caught.exception
                self.assertEqual(exc.code, "unreadable")
                self.assertEqual(exc.status, 503)
                self.assertEqual(exc.message, "document is unreadable")
                envelope = exc.to_envelope(data_root=root, clock=lambda: FIXED_NOW)
                serialized = json.dumps(envelope)
                self.assertNotIn(str(root), serialized)
                self.assertNotIn("PermissionError", serialized)
                self.assertNotIn("Traceback", serialized)
            else:  # pragma: no cover - root can read chmod 000; exercise mapping explicitly
                with mock.patch.object(
                    documents,
                    "_read_document_bytes",
                    side_effect=paths.PathUnreadableError(),
                ):
                    with self.assertRaises(DashboardError) as caught:
                        documents.build_document_data(cfg, pid, "IDEA.md")
                self.assertEqual(caught.exception.code, "unreadable")
                self.assertEqual(caught.exception.status, 503)

    def test_markdown_redaction_scrubs_session_ids_token_paths_hashes_and_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            pid = info.project_id
            source = (
                "# Idea heading\n\n"
                f"Session {CANARY_MARKDOWN_SES} and session_id={CANARY_MARKDOWN_PLAIN}.\n"
                f"source_session: {CANARY_MARKDOWN_SOURCE}\n"
                f"parent_session_extra={CANARY_MARKDOWN_PLAIN}\n"
                f"Token path .opencode/plugins/.runtime-token and "
                f"{root}/.opencode/plugins/.runtime-token.\n"
                f"plugin_token_sha256={CANARY_MARKDOWN_HASH}\n"
                f"token_sha256={CANARY_MARKDOWN_HASH}\n"
                f"token={CANARY_MARKDOWN_TOKEN}\n"
                f"State path {root}/.autonomous/projects/{pid}/state.json and /home/user/secret.txt.\n"
                "\n- list item with `code` preserved\n"
            )
            doc = info.project_dir / "IDEA.md"
            doc.write_text(source, encoding="utf-8")
            raw = doc.read_bytes()
            data = documents.build_document_data(cfg, pid, "IDEA.md")
            content = data["content"]
            serialized = json.dumps(data, ensure_ascii=False)
            for forbidden in (
                CANARY_MARKDOWN_SES,
                CANARY_MARKDOWN_PLAIN,
                CANARY_MARKDOWN_SOURCE,
                CANARY_MARKDOWN_HASH,
                CANARY_MARKDOWN_TOKEN,
                ".runtime-token",
                str(root),
                "/home/user",
            ):
                self.assertNotIn(forbidden, serialized)
            self.assertIn("# Idea heading", content)
            self.assertIn("- list item with `code` preserved", content)
            self.assertIn("\n\n", content)
            self.assertIn("ses_<redacted>", content)
            self.assertIn("<redacted-session>", content)
            self.assertIn("<token-path>", content)
            self.assertIn("<redacted-token>", content)
            self.assertIn("<path>", content)
            # Digest/size are of the raw (unredacted) on-disk bytes.
            self.assertEqual(data["sha256"], hashlib.sha256(raw).hexdigest())
            self.assertEqual(data["size_bytes"], len(raw))
            self.assertNotEqual(content.encode("utf-8"), raw)

    def test_query_params_rejected_and_revision_changes_with_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            pid = info.project_id
            revision_before = store.load_snapshot(cfg, pid).revision
            list_response = documents.build_documents_response(cfg, pid)
            get_response = documents.build_document_response(cfg, pid, "IDEA.md")
            self.assertEqual(list_response["revision"], revision_before)
            self.assertEqual(get_response["revision"], revision_before)
            self.assertEqual(list_response["generated_at"], "2026-12-30T12:05:00+00:00")
            self.assertEqual(get_response["generated_at"], "2026-12-30T12:05:00+00:00")

            for source in ("foo=1", "limit=1", {"foo": "1"}, [("foo", "1")]):
                with self.subTest(source=source):
                    with self.assertRaises(DashboardError) as caught:
                        documents.build_documents_data(cfg, pid, query=source)
                    self.assertEqual(caught.exception.code, "invalid_request")
                    self.assertEqual(caught.exception.status, 400)
                    with self.assertRaises(DashboardError) as caught:
                        documents.build_document_data(cfg, pid, "IDEA.md", params=source)
                    self.assertEqual(caught.exception.code, "invalid_request")
                    self.assertEqual(caught.exception.status, 400)

            # Empty query forms are accepted.
            documents.build_documents_data(cfg, pid, query="")
            documents.build_document_data(cfg, pid, "IDEA.md", query={})

            state_path = root / ".autonomous/projects" / pid / "state.json"
            state = read_json(state_path)
            state["updated_at"] = "2026-12-30T12:06:00+00:00"
            write_json(state_path, state)
            revision_after = store.load_snapshot(cfg, pid).revision
            self.assertNotEqual(revision_after, revision_before)
            self.assertEqual(documents.build_documents_response(cfg, pid)["revision"], revision_after)
            self.assertEqual(
                documents.build_document_response(cfg, pid, "IDEA.md")["revision"],
                revision_after,
            )

    def test_raw_state_json_secret_token_and_source_never_served_or_leaked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            pid = info.project_id
            before = fingerprint_tree(root)
            # None of these are allowlisted; none may return content.
            for candidate in (
                "state.json",
                "config.json",
                "PLANNING/discovery.json",
                "PLANNING/plan-v1.json",
                "RESULTS/T-001-attempt-1-backend-engineer.json",
                "REVIEWS/planning/architecture-review-v1.json",
                ".env",
                ".opencode/plugins/.runtime-token",
                "orchestration/orchctl.py",
                "dashboard/documents.py",
            ):
                with self.subTest(candidate=candidate):
                    with self.assertRaises(DashboardError) as caught:
                        documents.build_document_data(cfg, pid, candidate)
                    self.assertEqual(caught.exception.status, 400)
                    serialized = json.dumps(caught.exception.to_envelope(data_root=root))
                    for forbidden in (
                        "schema_version",
                        "plugin_token_sha256",
                        info.token,
                        info.token_sha256,
                        "def main",
                        str(root),
                    ):
                        self.assertNotIn(forbidden, serialized)

            listed = json.dumps(documents.build_documents_response(cfg, pid))
            for forbidden in (
                "schema_version",
                "plugin_token_sha256",
                info.token,
                info.token_sha256,
                ".runtime-token",
                str(root),
            ):
                self.assertNotIn(forbidden, listed)
            self.assertEqual(fingerprint_tree(root), before)

            # Activity/documents modules never directly open/read/write/stat files,
            # spawn processes or reference token/secret path literals.
            for module in (activity, documents):
                assert_static_module_safety(self, module)

    def test_static_ast_no_direct_io_write_process_or_secret_literals(self) -> None:
        for module in (activity, documents):
            with self.subTest(module=module.__name__):
                assert_static_module_safety(self, module)

    def test_arbitrary_task_files_not_listed_and_unlisted_valid_task_404_without_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            pid = info.project_id
            # A non-canonical TASKS file is allowed by pattern but not listed.
            extra = info.project_dir / "TASKS" / "UNLISTED.md"
            extra.write_text("# Unlisted\n\nNot in state.tasks.\n", encoding="utf-8")
            listed_ids = [
                entry["doc_id"]
                for entry in documents.build_documents_data(cfg, pid)["documents"]
            ]
            self.assertNotIn("TASKS/UNLISTED.md", listed_ids)
            # Missing syntactically-valid task file is a structured 404.
            with self.assertRaises(DashboardError) as caught:
                documents.build_document_data(cfg, pid, "TASKS/T-9999.md")
            self.assertEqual(caught.exception.code, "document_not_found")
            self.assertEqual(caught.exception.status, 404)
            # Invalid arbitrary TASKS names are rejected as not allowlisted.
            for doc_id in (
                "TASKS/../state.json",
                "TASKS/T-001.txt",
                "TASKS/T.001.md",
                "TASKS/not a task.md",
                "TASKS/sub/T-001.md",
            ):
                with self.subTest(doc_id=doc_id):
                    with self.assertRaises(DashboardError) as caught:
                        documents.build_document_data(cfg, pid, doc_id)
                    self.assertIn(caught.exception.status, {400, 404})
                    self.assertEqual(caught.exception.status, 400)


if __name__ == "__main__":
    unittest.main()
