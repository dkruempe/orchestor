"""Tests for the read-only orchctl adapter (T-008).

Covers lock usability pre-checks (absent/non-writable/symlink/non-regular),
fixed argv/sanitized environment/deadline/shell=False, bounded output, semaphore
cap and structured saturation, per-key single-flight/debounce, input-fingerprint
cache invalidation (state/config/agent/plugin/opencode) without content reads,
symlink fingerprint rejection, corrupt-state/raw-stderr sanitization, transient
errors not cached, canonical model-consistency parity with direct copied
orchctl, and static/instrumented proof that dashboard modules never open or
stat token/secret paths.
"""
from __future__ import annotations

import ast
import builtins
import concurrent.futures
import hashlib
import json
import os
import stat
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest import mock

from dashboard import orchctl_adapter, paths, redaction
from dashboard.config import DashboardConfig
from dashboard.tests import fixtures

FIXED_NOW = datetime(2026, 12, 30, 12, 0, 0, tzinfo=timezone.utc)
PLUGIN_SHA = "c" * 64
TOKEN_SHA = "a" * 64


class MutableClock:
    def __init__(self, start: datetime = FIXED_NOW) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now = self.now + timedelta(seconds=seconds)


def fingerprint_tree(root: Path) -> dict[str, tuple[Any, ...]]:
    """Record content/mode/mtime/size/symlink state of a temp tree."""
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


def make_adapter(
    root: Path,
    *,
    clock: MutableClock | None = None,
    runner: Any = None,
    **kwargs: Any,
) -> orchctl_adapter.OrchctlAdapter:
    clock = clock or MutableClock()
    config = DashboardConfig(
        data_root=root,
        static_root=root / "dashboard" / "static",
        clock=clock,
        port=0,
    )
    return orchctl_adapter.OrchctlAdapter(config, runner=runner, **kwargs)


def status_payload(project_id: str, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "project_id": project_id,
        "stage": "EXECUTING",
        "plan_version": 1,
        "approved_plan_version": 1,
        "current_wave": "W4",
        "updated_at": "2026-12-30T12:00:00+00:00",
        "tasks": {"T-001": "IN_PROGRESS"},
        "waves": {"W4": "IN_PROGRESS"},
        "model_lock": {
            "model_id": fixtures.MODEL_ID,
            "provider_id": fixtures.PROVIDER_ID,
            "model": fixtures.MODEL_NAME,
            "variant": fixtures.MODEL_VARIANT,
            "version": 1,
            "source": "opencode-session-api",
            "created_at": "2026-12-30T12:00:01+00:00",
            "plugin_sha256": PLUGIN_SHA,
            "runtime_enforcement": "local_plugin",
            "migrations": 0,
        },
        "model_consistency": {
            "overall": "CONFIGURATION_VERIFIED",
            "pass": True,
            "configured_agents": 29,
            "consistent_agents": 29,
            "delegation_checks": 0,
            "verified_delegations": 0,
            "runtime_observations": 0,
            "runtime_coverage": "UNAVAILABLE",
            "mismatches": 0,
            "runtime_status": "UNAVAILABLE",
        },
        "next_actions": ["Monitor in-progress tasks and verify deliverables: T-001."],
    }
    payload.update(overrides)
    return payload


def validate_payload(project_id: str, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "ok": True,
        "project_id": project_id,
        "stage": "EXECUTING",
        "errors": [],
        "warnings": [],
        "counts": {"errors": 0, "warnings": 0},
        "model_lock": status_payload(project_id)["model_lock"],
        "model_consistency": status_payload(project_id)["model_consistency"],
    }
    payload.update(overrides)
    return payload


def recover_payload(project_id: str, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "project_id": project_id,
        "stage": "EXECUTING",
        "plan_version": 1,
        "current_wave": "W4",
        "validation_errors": [],
        "warnings": [],
        "model_lock": status_payload(project_id)["model_lock"],
        "model_consistency": status_payload(project_id)["model_consistency"],
        "model_remediation": {},
        "in_progress": [],
        "next_actions": ["Monitor in-progress tasks and verify deliverables: T-001."],
        "resume_from": "latest verified checkpoint",
    }
    payload.update(overrides)
    return payload


def outcome_for_payload(payload: dict[str, Any], exit_code: int = 0) -> orchctl_adapter.SpawnOutcome:
    return orchctl_adapter.SpawnOutcome(
        exit_code=exit_code,
        stdout=json.dumps(payload).encode("utf-8"),
        stderr=b"",
    )


def observe_inputs(root: Path, project_id: str) -> tuple[str, str]:
    """Return the same verified (revision, fingerprint) observation as the adapter."""
    return (
        orchctl_adapter._current_state_revision(root, project_id),
        orchctl_adapter.compute_input_fingerprint(root, project_id),
    )


class StubRunner:
    def __init__(self, handler: Any) -> None:
        self.handler = handler
        self.calls: list[dict[str, Any]] = []

    def __call__(
        self,
        argv: list[str],
        *,
        cwd: Any,
        env: Any,
        deadline_seconds: float,
        max_output_bytes: int,
    ) -> orchctl_adapter.SpawnOutcome:
        call = {
            "argv": list(argv),
            "cwd": cwd,
            "env": dict(env),
            "deadline_seconds": deadline_seconds,
            "max_output_bytes": max_output_bytes,
        }
        self.calls.append(call)
        return self.handler(call)


def payload_runner(call: dict[str, Any]) -> orchctl_adapter.SpawnOutcome:
    argv = call["argv"]
    pid = argv[argv.index("--project") + 1]
    subcommand = argv[-1]
    if subcommand == "validate":
        return outcome_for_payload(validate_payload(pid))
    if subcommand == "recover":
        return outcome_for_payload(recover_payload(pid))
    return outcome_for_payload(status_payload(pid))


class AdapterStaticContractTests(unittest.TestCase):
    def test_only_validate_recover_status_allowed_and_fixed_argv(self) -> None:
        self.assertEqual(
            orchctl_adapter.ORCHCTL_READONLY_SUBCOMMANDS,
            ("validate", "recover", "status"),
        )
        for subcommand in ("validate", "recover", "status"):
            self.assertEqual(
                orchctl_adapter.build_orchctl_argv("project-01", subcommand),
                [
                    "python3",
                    "-B",
                    "orchestration/orchctl.py",
                    "--project",
                    "project-01",
                    subcommand,
                ],
            )
        for bad in ("show", "render", "task-assign", "wave-start", "init", "config-show", ""):
            with self.subTest(subcommand=bad):
                with self.assertRaises(ValueError):
                    orchctl_adapter.build_orchctl_argv("project-01", bad)
        for bad_pid in ("../x", "a/b", "secrets.yaml", ""):
            with self.subTest(pid=bad_pid):
                with self.assertRaises(paths.PathValidationError):
                    orchctl_adapter.build_orchctl_argv(bad_pid, "status")

    def test_invalid_subcommand_and_project_id_never_spawn(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            runner = StubRunner(payload_runner)
            adapter = make_adapter(root, runner=runner)
            result = adapter.invoke(info.project_id, "show")
            self.assertFalse(result.ok)
            self.assertEqual(result.error_code, "invalid_request")
            self.assertEqual(result.status_code, 400)
            self.assertFalse(result.meta["spawned"])
            self.assertEqual(adapter.spawn_count, 0)
            self.assertEqual(runner.calls, [])

            for bad_pid, code in (
                ("../escape", "invalid_project_id"),
                ("a/b", "invalid_project_id"),
                ("secrets.yaml", "secret_path_rejected"),
                ("", "invalid_project_id"),
            ):
                with self.subTest(pid=bad_pid):
                    res = adapter.status(bad_pid)
                    self.assertFalse(res.ok)
                    self.assertEqual(res.error_code, code)
                    self.assertEqual(res.status_code, 400)
            self.assertEqual(adapter.spawn_count, 0)
            self.assertEqual(runner.calls, [])

    def test_static_ast_audit_no_direct_token_or_secret_file_open(self) -> None:
        dashboard_dir = Path(__file__).resolve().parents[1]
        modules = sorted(dashboard_dir.glob("*.py"))
        self.assertIn(dashboard_dir / "orchctl_adapter.py", modules)
        sensitive_markers = (
            ".runtime-token",
            ".env",
            "secrets.yaml",
            "secrets.yml",
            "credentials.json",
            ".pem",
            ".key",
            ".p12",
            ".pfx",
            ".p8",
            ".jks",
            "id_rsa",
            "id_ed25519",
            "id_ecdsa",
            "id_dsa",
        )

        def call_name(node: ast.AST) -> str:
            if isinstance(node, ast.Name):
                return node.id
            if isinstance(node, ast.Attribute):
                if isinstance(node.value, ast.Name):
                    return f"{node.value.id}.{node.attr}"
                return node.attr
            return ""

        def is_open_call(node: ast.Call) -> bool:
            name = call_name(node.func)
            if name in {"open", "io.open", "os.open", "builtins.open"}:
                return True
            attr = getattr(node.func, "attr", "")
            return attr in {"open", "read_text", "read_bytes", "write_text", "write_bytes"}

        violations: list[str] = []
        for module_path in modules:
            source = module_path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(module_path))
            if module_path.name == "orchctl_adapter.py":
                # The adapter delegates every open/read to dashboard.paths/store
                # helpers and never directly opens files itself.
                for node in ast.walk(tree):
                    if isinstance(node, ast.Call):
                        name = call_name(node.func)
                        if name in {"open", "io.open", "os.open", "builtins.open"}:
                            violations.append(f"{module_path.name}:{node.lineno}: direct {name}")
                        if getattr(node.func, "attr", "") in {"read_text", "read_bytes", "write_text", "write_bytes"}:
                            violations.append(
                                f"{module_path.name}:{node.lineno}: direct .{node.func.attr}"
                            )
                self.assertNotIn(".runtime-token", source)
                self.assertNotIn("PLUGIN_TOKEN_REL", source)
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call) or not is_open_call(node):
                    continue
                for sub in ast.walk(node):
                    if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                        for marker in sensitive_markers:
                            if marker in sub.value:
                                violations.append(
                                    f"{module_path.name}:{node.lineno}: open call literal contains {marker!r}"
                                )
        self.assertEqual(violations, [])

    def test_instrumented_adapter_never_accesses_token_or_secret_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "canary")
            self.assertTrue((root / fixtures.TOKEN_REL).is_file())
            token_before = (root / fixtures.TOKEN_REL).read_bytes()
            adapter = make_adapter(root)
            accessed: list[tuple[str, str]] = []
            orig_os_open = os.open
            orig_os_stat = os.stat
            orig_os_lstat = os.lstat
            orig_builtin_open = builtins.open
            orig_io_open = None
            try:
                import io as _io

                orig_io_open = _io.open
            except Exception:  # pragma: no cover
                pass

            def record(label: str, value: Any) -> None:
                if isinstance(value, (str, bytes, os.PathLike)):
                    try:
                        text = os.fspath(value)
                    except TypeError:
                        text = str(value)
                    if isinstance(text, bytes):
                        text = text.decode("utf-8", "replace")
                    accessed.append((label, text))

            def rec_os_open(path: Any, *args: Any, **kwargs: Any) -> Any:
                record("os.open", path)
                return orig_os_open(path, *args, **kwargs)

            def rec_os_stat(path: Any, *args: Any, **kwargs: Any) -> Any:
                record("os.stat", path)
                return orig_os_stat(path, *args, **kwargs)

            def rec_os_lstat(path: Any, *args: Any, **kwargs: Any) -> Any:
                record("os.lstat", path)
                return orig_os_lstat(path, *args, **kwargs)

            def rec_builtin_open(file: Any, *args: Any, **kwargs: Any) -> Any:
                record("open", file)
                return orig_builtin_open(file, *args, **kwargs)

            patches: list[Any] = [
                mock.patch("os.open", side_effect=rec_os_open),
                mock.patch("os.stat", side_effect=rec_os_stat),
                mock.patch("os.lstat", side_effect=rec_os_lstat),
                mock.patch("builtins.open", side_effect=rec_builtin_open),
            ]
            if orig_io_open is not None:
                def rec_io_open(file: Any, *args: Any, **kwargs: Any) -> Any:
                    record("io.open", file)
                    return orig_io_open(file, *args, **kwargs)

                patches.append(mock.patch("io.open", side_effect=rec_io_open))
            for patcher in patches:
                patcher.start()
            try:
                result = adapter.status(info.project_id)
            finally:
                for patcher in reversed(patches):
                    patcher.stop()
            self.assertTrue(result.ok, result.error_message)
            self.assertTrue(accessed)
            for label, value in accessed:
                with self.subTest(label=label, value=value):
                    self.assertNotIn(".runtime-token", value)
                    self.assertNotIn(".env", value)
                    self.assertFalse(paths.is_secret_path(value))
            self.assertEqual((root / fixtures.TOKEN_REL).read_bytes(), token_before)

    def test_fingerprint_never_reads_config_catalog_agent_plugin_or_opencode_content(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            runner = StubRunner(payload_runner)
            adapter = make_adapter(root, runner=runner)
            reads: list[str] = []
            original = paths.safe_read_bytes

            def rec_safe_read(data_root: Any, rel: str, *, max_bytes: int | None = None) -> bytes:
                reads.append(rel)
                return original(data_root, rel, max_bytes=max_bytes)

            with mock.patch.object(paths, "safe_read_bytes", side_effect=rec_safe_read):
                result = adapter.status(info.project_id)
            self.assertTrue(result.ok)
            # state.json is read pre- and post-invocation (revision verification);
            # no fingerprinted config/catalog/agent/plugin/opencode content is read.
            state_rel = paths.project_state_relpath(info.project_id)
            self.assertEqual(reads, [state_rel, state_rel])


class LockPrecheckTests(unittest.TestCase):
    def test_absent_lock_returns_degraded_with_zero_spawn_create_or_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "lock-absent")
            lock_path = root / ".autonomous" / ".lock"
            self.assertFalse(lock_path.exists())
            before = fingerprint_tree(root)
            runner = StubRunner(payload_runner)
            adapter = make_adapter(root, runner=runner)
            result = adapter.status(info.project_id)
            after = fingerprint_tree(root)
            self.assertFalse(result.ok)
            self.assertTrue(result.degraded)
            self.assertEqual(result.error_code, "lock_unavailable")
            self.assertEqual(result.status_code, 503)
            self.assertEqual(result.details["reason"], "lock_missing")
            self.assertFalse(result.meta["spawned"])
            self.assertEqual(result.meta["cache_status"], "unavailable")
            self.assertEqual(adapter.spawn_count, 0)
            self.assertEqual(runner.calls, [])
            self.assertEqual(before, after)
            self.assertFalse(lock_path.exists())
            self.assertNotIn(str(root), json.dumps(result.as_dict()))

    def test_0444_nonwritable_lock_rejected_even_as_root_no_spawn_or_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "lock-readonly")
            lock_path = root / ".autonomous" / ".lock"
            self.assertEqual(stat.S_IMODE(os.lstat(lock_path).st_mode), 0o444)
            lock_bytes = lock_path.read_bytes()
            lock_stat = os.lstat(lock_path)
            before = fingerprint_tree(root)
            runner = StubRunner(payload_runner)
            adapter = make_adapter(root, runner=runner)
            result = adapter.validate(info.project_id)
            after = fingerprint_tree(root)
            self.assertFalse(result.ok)
            self.assertTrue(result.degraded)
            self.assertEqual(result.error_code, "lock_unavailable")
            self.assertEqual(result.status_code, 503)
            self.assertEqual(result.details["reason"], "lock_not_writable")
            self.assertFalse(result.meta["spawned"])
            self.assertEqual(adapter.spawn_count, 0)
            self.assertEqual(runner.calls, [])
            self.assertEqual(before, after)
            self.assertEqual(lock_path.read_bytes(), lock_bytes)
            self.assertEqual(stat.S_IMODE(os.lstat(lock_path).st_mode), 0o444)
            self.assertEqual(os.lstat(lock_path).st_mtime_ns, lock_stat.st_mtime_ns)

    def test_symlink_nonregular_unreadable_lock_rejected_without_spawn(self) -> None:
        cases = (
            ("lock-symlink", "lock_symlink", "lock_unavailable"),
            ("lock-nonregular", "lock_not_regular", "lock_unavailable"),
            ("lock-unreadable", "lock_not_writable", "lock_unavailable"),
        )
        for variant, reason, code in cases:
            with self.subTest(variant=variant):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    info = fixtures.build_variant_root(root, variant)
                    before = fingerprint_tree(root)
                    runner = StubRunner(payload_runner)
                    adapter = make_adapter(root, runner=runner)
                    result = adapter.status(info.project_id)
                    after = fingerprint_tree(root)
                    self.assertFalse(result.ok)
                    self.assertTrue(result.degraded)
                    self.assertEqual(result.error_code, code)
                    self.assertEqual(result.status_code, 503)
                    self.assertEqual(result.details["reason"], reason)
                    self.assertEqual(adapter.spawn_count, 0)
                    self.assertEqual(runner.calls, [])
                    self.assertEqual(before, after)

    def test_autonomous_missing_or_symlink_lock_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            outside = root / "outside-autonomous"
            outside.mkdir()
            (outside / "projects").mkdir()
            shutil_root = root / "auto-symlink"
            shutil_root.mkdir()
            (shutil_root / ".autonomous").symlink_to(outside, target_is_directory=True)
            runner = StubRunner(payload_runner)
            adapter = make_adapter(shutil_root, runner=runner)
            before = fingerprint_tree(shutil_root)
            result = adapter.status(info.project_id)
            self.assertEqual(result.error_code, "lock_unavailable")
            self.assertEqual(result.details["reason"], "autonomous_dir_symlink")
            self.assertEqual(adapter.spawn_count, 0)
            self.assertEqual(runner.calls, [])
            self.assertEqual(fingerprint_tree(shutil_root), before)

            empty_root = root / "no-autonomous"
            empty_root.mkdir()
            adapter2 = make_adapter(empty_root, runner=runner)
            result2 = adapter2.status(info.project_id)
            self.assertEqual(result2.error_code, "lock_unavailable")
            self.assertEqual(result2.details["reason"], "autonomous_dir_missing")
            self.assertEqual(adapter2.spawn_count, 0)


class ProcessInvocationTests(unittest.TestCase):
    def test_fixed_argv_sanitized_env_cwd_shell_false_and_deadline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            adapter = make_adapter(root)
            captured: dict[str, Any] = {}
            real_popen = orchctl_adapter.subprocess.Popen

            def fake_popen(*args: Any, **kwargs: Any) -> Any:
                captured["args"] = args
                captured["kwargs"] = kwargs
                return real_popen(*args, **kwargs)

            env_extra = {
                "OPENCODE_SESSION_ID": "ses_should_not_leak",
                "ORCHESTRATION_PLUGIN_TOKEN": "f" * 64,
                "ORCHESTRATION_PROJECT": "other-project",
            }
            with mock.patch.dict(os.environ, env_extra, clear=False):
                with mock.patch.object(orchctl_adapter.subprocess, "Popen", side_effect=fake_popen):
                    result = adapter.status(info.project_id)
            self.assertTrue(result.ok, result.error_message)
            self.assertIn("args", captured)
            self.assertIn("kwargs", captured)
            kwargs = captured["kwargs"]
            argv = list(captured["args"][0])
            self.assertEqual(
                argv,
                [
                    "python3",
                    "-B",
                    "orchestration/orchctl.py",
                    "--project",
                    info.project_id,
                    "status",
                ],
            )
            self.assertIs(kwargs["shell"], False)
            self.assertEqual(kwargs["cwd"], str(root))
            self.assertEqual(kwargs["stdin"], orchctl_adapter.subprocess.DEVNULL)
            self.assertEqual(kwargs["stdout"], orchctl_adapter.subprocess.PIPE)
            self.assertEqual(kwargs["stderr"], orchctl_adapter.subprocess.PIPE)
            env = kwargs["env"]
            self.assertTrue(set(env.keys()) <= orchctl_adapter.ALLOWED_ENV_KEYS)
            self.assertIn("PATH", env)
            self.assertIn("LANG", env)
            self.assertIn("LC_ALL", env)
            for forbidden in (
                "OPENCODE_SESSION_ID",
                "ORCHESTRATION_PLUGIN_TOKEN",
                "ORCHESTRATION_PROJECT",
            ):
                self.assertNotIn(forbidden, env)
            self.assertEqual(kwargs.get("env", {}).get("OPENCODE_SESSION_ID"), None)
            self.assertEqual(result.meta["combined_deadline_seconds"], 3.0)
            self.assertEqual(result.meta["semaphore_max"], 2)
            self.assertEqual(result.meta["max_output_bytes"], config_max_output())

    def test_all_three_subcommands_use_fixed_argv_and_parse_canonical_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            runner = StubRunner(payload_runner)
            adapter = make_adapter(root, runner=runner)
            results = {
                "validate": adapter.validate(info.project_id),
                "recover": adapter.recover(info.project_id),
                "status": adapter.status(info.project_id),
            }
            self.assertEqual(adapter.spawn_count, 3)
            self.assertEqual(len(runner.calls), 3)
            for index, subcommand in enumerate(("validate", "recover", "status")):
                call = runner.calls[index]
                self.assertEqual(
                    call["argv"],
                    [
                        "python3",
                        "-B",
                        "orchestration/orchctl.py",
                        "--project",
                        info.project_id,
                        subcommand,
                    ],
                )
                self.assertEqual(Path(call["cwd"]), root)
                self.assertTrue(set(call["env"].keys()) <= orchctl_adapter.ALLOWED_ENV_KEYS)
                self.assertEqual(call["deadline_seconds"], 3.0)
                self.assertEqual(call["max_output_bytes"], config_max_output())
                result = results[subcommand]
                self.assertTrue(result.ok)
                self.assertFalse(result.error_code)
                self.assertEqual(result.meta["subcommand"], subcommand)
                self.assertIsInstance(result.model_lock, dict)
                self.assertIsInstance(result.model_consistency, dict)
                self.assertEqual(result.model_consistency["overall"], "CONFIGURATION_VERIFIED")
            self.assertTrue(results["validate"].validation["ok"])
            self.assertEqual(results["validate"].validation["errors"], [])
            self.assertTrue(results["recover"].validation["ok"])
            self.assertEqual(results["recover"].next_actions, ["Monitor in-progress tasks and verify deliverables: T-001."])
            self.assertEqual(results["status"].next_actions, ["Monitor in-progress tasks and verify deliverables: T-001."])
            for result in results.values():
                for key in (
                    "cached_at",
                    "fingerprint",
                    "revision",
                    "refreshing",
                    "cache_status",
                    "cache_ttl_seconds",
                    "debounce_seconds",
                    "combined_deadline_seconds",
                    "semaphore_max",
                    "spawned",
                    "spawn_count",
                ):
                    self.assertIn(key, result.meta)
                self.assertRegex(result.meta["fingerprint"], r"^[0-9a-f]{64}$")
                self.assertRegex(result.meta["revision"], r"^sha256:[0-9a-f]{64}$")

    def test_timeout_is_bounded_structured_and_not_cached(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            orchctl_path = root / "orchestration" / "orchctl.py"
            original_orchctl = orchctl_path.read_bytes()
            orchctl_path.write_text(
                "import time\ntime.sleep(5)\n",
                encoding="utf-8",
            )
            clock = MutableClock()
            adapter = make_adapter(root, clock=clock, deadline_seconds=0.25)
            started = time.monotonic()
            result = adapter.status(info.project_id)
            elapsed = time.monotonic() - started
            self.assertFalse(result.ok)
            self.assertTrue(result.degraded)
            self.assertEqual(result.error_code, "engine_timeout")
            self.assertEqual(result.status_code, 503)
            self.assertEqual(result.meta["combined_deadline_seconds"], 0.25)
            self.assertEqual(adapter.spawn_count, 1)
            self.assertLess(elapsed, 2.0)
            self.assertFalse(result.meta["cacheable"])
            self.assertNotIn(str(root), json.dumps(result.as_dict()))
            # Timeouts are transient: never TTL-cached and never debounce-reused, so
            # the repaired result is observed on the very next request even within
            # the debounce window and cache TTL.
            orchctl_path.write_bytes(original_orchctl)
            repaired = adapter.status(info.project_id)
            self.assertTrue(repaired.ok, repaired.error_message)
            self.assertFalse(repaired.degraded)
            self.assertEqual(repaired.meta["cache_status"], "miss")
            self.assertTrue(repaired.meta["spawned"])
            self.assertEqual(adapter.spawn_count, 2)
            # The healthy result is TTL-cached now; a repeat does not spawn again.
            hit = adapter.status(info.project_id)
            self.assertEqual(hit.meta["cache_status"], "hit")
            self.assertEqual(adapter.spawn_count, 2)

    def test_excessive_engine_output_is_bounded_and_degraded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            (root / "orchestration" / "orchctl.py").write_text(
                "import sys\nsys.stdout.write('x' * 400000)\n",
                encoding="utf-8",
            )
            adapter = make_adapter(root, deadline_seconds=2.0)
            result = adapter.status(info.project_id)
            self.assertFalse(result.ok)
            self.assertTrue(result.degraded)
            self.assertEqual(result.error_code, "engine_degraded")
            self.assertEqual(result.status_code, 503)
            self.assertEqual(result.details["reason"], "output_limit_exceeded")
            self.assertEqual(adapter.spawn_count, 1)
            serialized = json.dumps(result.as_dict())
            self.assertLess(len(serialized), 10000)
            self.assertNotIn("xxxxxxxxxx" * 100, serialized)


def config_max_output() -> int:
    from dashboard.config import ORCHCTL_MAX_OUTPUT_BYTES

    return ORCHCTL_MAX_OUTPUT_BYTES


class ScrubbingAndParsingTests(unittest.TestCase):
    def test_corrupt_state_engine_failure_is_degraded_and_sanitized(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "corrupt-state")
            adapter = make_adapter(root)
            result = adapter.status(info.project_id)
            self.assertFalse(result.ok)
            self.assertTrue(result.degraded)
            self.assertEqual(result.error_code, "engine_degraded")
            self.assertEqual(result.status_code, 503)
            self.assertEqual(adapter.spawn_count, 1)
            serialized = json.dumps(result.as_dict())
            self.assertNotIn(str(root), serialized)
            self.assertNotIn("/tmp/", serialized)
            self.assertNotIn("Traceback", serialized)
            self.assertNotIn("plugin_token_sha256", serialized)
            self.assertIsNotNone(result.error_message)
            self.assertIn("<path>", result.error_message)
            self.assertNotIn(str(root), result.error_message)

    def test_raw_stderr_traceback_and_secret_json_error_scrubbed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            secret_token = "b" * 64
            error_json = {
                "ok": False,
                "error": (
                    f"invalid JSON in {root}/.autonomous/projects/{info.project_id}/state.json; "
                    ".opencode/plugins/.runtime-token "
                    f"plugin_token_sha256={secret_token} session ses_CANARY123 "
                    "/home/user/private/app.py"
                ),
            }
            runner = StubRunner(
                lambda call: orchctl_adapter.SpawnOutcome(
                    exit_code=2,
                    stdout=b"",
                    stderr=json.dumps(error_json).encode("utf-8"),
                )
            )
            adapter = make_adapter(root, runner=runner)
            result = adapter.validate(info.project_id)
            self.assertFalse(result.ok)
            self.assertTrue(result.degraded)
            self.assertEqual(result.error_code, "engine_degraded")
            self.assertEqual(result.status_code, 503)
            serialized = json.dumps(result.as_dict())
            for forbidden in (
                str(root),
                "/home/user",
                ".opencode/plugins/.runtime-token",
                secret_token,
                "plugin_token_sha256",
                "ses_CANARY123",
                "Traceback",
            ):
                self.assertNotIn(forbidden, serialized)
            self.assertIn("<path>", result.error_message)
            self.assertIn("<token-path>", result.error_message)
            self.assertIn("ses_<redacted>", result.error_message)

            raw_traceback = (
                f"Traceback (most recent call last):\n"
                f'  File "{root}/orchestration/orchctl.py", line 9, in main\n'
                f"    raise RuntimeError('boom {root}/state.json')\n"
                "RuntimeError: raw stderr .opencode/plugins/.runtime-token ses_RAW123 "
                f"plugin_token_sha256={secret_token}\n"
            )
            raw_runner = StubRunner(
                lambda call: orchctl_adapter.SpawnOutcome(
                    exit_code=2,
                    stdout=b"",
                    stderr=raw_traceback.encode("utf-8"),
                )
            )
            adapter2 = make_adapter(root, runner=raw_runner)
            result2 = adapter2.status(info.project_id)
            self.assertFalse(result2.ok)
            self.assertEqual(result2.error_code, "engine_degraded")
            self.assertEqual(result2.error_message, "engine command failed with exit code 2")
            raw_serialized = json.dumps(result2.as_dict())
            for forbidden in (
                "Traceback",
                "RuntimeError",
                str(root),
                ".runtime-token",
                "ses_RAW123",
                secret_token,
                "raw stderr",
            ):
                self.assertNotIn(forbidden, raw_serialized)

    def test_validation_errors_model_consistency_and_next_actions_are_scrubbed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            token_hash = "d" * 64
            session = "ses_LEAK_ABC123"
            dirty_text = (
                f"bad ref {root}/.autonomous/projects/{info.project_id}/STATE.md "
                ".opencode/plugins/.runtime-token "
                f"plugin_token_sha256={token_hash} {session}\n"
                "Traceback (most recent call last):\n"
                f'  File "{root}/x.py", line 1, in <module>\n'
                "ValueError: boom"
            )
            runner = StubRunner(
                lambda call: outcome_for_payload(
                    validate_payload(
                        info.project_id,
                        ok=False,
                        errors=[dirty_text],
                        warnings=[f"warning {session} {root}/x"],
                        counts={"errors": 1, "warnings": 1},
                        model_lock={
                            **status_payload(info.project_id)["model_lock"],
                            "plugin_token_sha256": token_hash,
                        },
                        model_consistency={
                            **status_payload(info.project_id)["model_consistency"],
                            "latest_mismatch": {
                                "id": "MV-009",
                                "session_id": session,
                                "reason": f"mismatch at {root}/x.py",
                            },
                        },
                    ),
                    exit_code=1,
                )
            )
            adapter = make_adapter(root, runner=runner)
            result = adapter.validate(info.project_id)
            self.assertTrue(result.ok)
            self.assertTrue(result.degraded)
            self.assertIsNone(result.error_code)
            self.assertEqual(result.status_code, 200)
            self.assertFalse(result.meta["cacheable"])
            serialized = json.dumps(result.as_dict())
            for forbidden in (
                str(root),
                ".runtime-token",
                token_hash,
                "plugin_token_sha256",
                session,
                "Traceback",
                "ValueError",
            ):
                self.assertNotIn(forbidden, serialized)
            self.assertFalse(result.validation["ok"])
            self.assertEqual(len(result.validation["errors"]), 1)
            self.assertNotIn("\n", result.validation["errors"][0])
            self.assertIn("plugin_sha256", result.model_lock)
            self.assertEqual(result.model_lock["plugin_sha256"], PLUGIN_SHA)
            self.assertEqual(result.model_consistency["latest_mismatch"]["session_id"], "ses_<redacted>")
            self.assertIn("<path>", result.model_consistency["latest_mismatch"]["reason"])
            self.assertEqual(len(result.validation["warnings"]), 1)
            self.assertNotIn("\n", result.validation["warnings"][0])


class CacheAndFingerprintTests(unittest.TestCase):
    def test_cache_hit_ttl_expiry_and_transient_validation_not_cached(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            clock = MutableClock()
            adapter = make_adapter(root, clock=clock)
            first = adapter.status(info.project_id)
            self.assertTrue(first.ok, first.error_message)
            self.assertFalse(first.degraded)
            self.assertEqual(first.meta["cache_status"], "miss")
            self.assertTrue(first.meta["spawned"])
            self.assertTrue(first.meta["cacheable"])
            self.assertEqual(adapter.spawn_count, 1)
            self.assertIsNotNone(first.cached_at)
            fingerprint = first.meta["fingerprint"]
            revision = first.meta["revision"]

            hit = adapter.status(info.project_id)
            self.assertEqual(hit.meta["cache_status"], "hit")
            self.assertFalse(hit.meta["spawned"])
            self.assertTrue(hit.meta["cached"])
            self.assertEqual(hit.meta["cached_at"], first.meta["cached_at"])
            self.assertEqual(adapter.spawn_count, 1)
            self.assertEqual(hit.meta["fingerprint"], fingerprint)
            self.assertEqual(hit.meta["revision"], revision)

            clock.advance(9.5)
            still_hit = adapter.status(info.project_id)
            self.assertEqual(still_hit.meta["cache_status"], "hit")
            self.assertEqual(adapter.spawn_count, 1)
            clock.advance(0.6)
            expired = adapter.status(info.project_id)
            self.assertEqual(expired.meta["cache_status"], "miss")
            self.assertTrue(expired.meta["spawned"])
            self.assertEqual(adapter.spawn_count, 2)

    def test_state_sync_transient_validation_error_is_not_debounced_or_ttl_cached(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            clock = MutableClock()
            adapter = make_adapter(root, clock=clock)
            healthy = adapter.validate(info.project_id)
            self.assertTrue(healthy.ok)
            self.assertEqual(healthy.meta["cacheable"], True)
            self.assertEqual(adapter.spawn_count, 1)
            self.assertEqual(adapter.validate(info.project_id).meta["cache_status"], "hit")
            self.assertEqual(adapter.spawn_count, 1)

            # Modify canonical state directly without re-rendering STATE.md so
            # real orchctl validate returns exit 1 with a STATE.md sync error.
            assert info.state_path is not None
            state = json.loads(info.state_path.read_text(encoding="utf-8"))
            state["updated_at"] = "2026-12-30T12:59:59+00:00"
            info.state_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")

            invalid = adapter.validate(info.project_id)
            self.assertTrue(invalid.ok)
            self.assertTrue(invalid.degraded)
            self.assertIsNone(invalid.error_code)
            self.assertEqual(invalid.status_code, 200)
            self.assertFalse(invalid.meta["cacheable"])
            self.assertEqual(invalid.meta["cache_status"], "miss")
            self.assertEqual(adapter.spawn_count, 2)
            self.assertFalse(invalid.validation["ok"])
            self.assertTrue(any("STATE.md is out of sync" in e for e in invalid.validation["errors"]))

            # Degraded/transient validation errors are never TTL-cached or
            # debounce-reused: the immediate repeat must spawn again.
            repeat = adapter.validate(info.project_id)
            self.assertTrue(repeat.degraded)
            self.assertEqual(repeat.meta["cache_status"], "miss")
            self.assertFalse(repeat.meta["cached"])
            self.assertFalse(repeat.meta["debounced"])
            self.assertEqual(repeat.meta["cacheable"], False)
            self.assertEqual(adapter.spawn_count, 3)

            # Past the 5s debounce but within the 10s TTL, a non-cached
            # transient error still spawns again.
            clock.advance(6.0)
            retried = adapter.validate(info.project_id)
            self.assertTrue(retried.degraded)
            self.assertEqual(retried.meta["cache_status"], "miss")
            self.assertEqual(retried.meta["cacheable"], False)
            self.assertEqual(adapter.spawn_count, 4)

    def test_degraded_status_not_cached_and_repaired_result_observed_next_request(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            clock = MutableClock()
            calls = {"count": 0}

            def unhealthy_then_healthy(call: dict[str, Any]) -> orchctl_adapter.SpawnOutcome:
                pid = call["argv"][call["argv"].index("--project") + 1]
                calls["count"] += 1
                if calls["count"] == 1:
                    unhealthy = {
                        **status_payload(pid)["model_consistency"],
                        "overall": "CONFIGURATION_INCONSISTENT",
                        "pass": False,
                        "mismatches": 1,
                    }
                    return outcome_for_payload(
                        status_payload(
                            pid,
                            current_wave="W-DEGRADED",
                            model_consistency=unhealthy,
                        )
                    )
                return outcome_for_payload(status_payload(pid, current_wave="W-REPAIRED"))

            adapter = make_adapter(root, clock=clock, runner=StubRunner(unhealthy_then_healthy))
            degraded = adapter.status(info.project_id)
            self.assertTrue(degraded.ok)
            self.assertTrue(degraded.degraded)
            self.assertEqual(degraded.meta["cache_status"], "miss")
            self.assertFalse(degraded.meta["cacheable"])
            self.assertEqual(degraded.data["current_wave"], "W-DEGRADED")
            self.assertEqual(adapter.spawn_count, 1)

            # Same revision/fingerprint within debounce and TTL: the repaired
            # healthy result must be observed on the next request.
            repaired = adapter.status(info.project_id)
            self.assertTrue(repaired.ok, repaired.error_message)
            self.assertFalse(repaired.degraded)
            self.assertTrue(repaired.meta["cacheable"])
            self.assertEqual(repaired.meta["cache_status"], "miss")
            self.assertTrue(repaired.meta["spawned"])
            self.assertEqual(repaired.data["current_wave"], "W-REPAIRED")
            self.assertEqual(adapter.spawn_count, 2)

            hit = adapter.status(info.project_id)
            self.assertEqual(hit.meta["cache_status"], "hit")
            self.assertFalse(hit.degraded)
            self.assertEqual(hit.data["current_wave"], "W-REPAIRED")
            self.assertEqual(adapter.spawn_count, 2)

    def test_state_sync_transient_error_repaired_is_observed_next_request(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            clock = MutableClock()
            calls = {"count": 0}

            def transient_then_repaired(call: dict[str, Any]) -> orchctl_adapter.SpawnOutcome:
                pid = call["argv"][call["argv"].index("--project") + 1]
                calls["count"] += 1
                if calls["count"] == 1:
                    return outcome_for_payload(
                        validate_payload(
                            pid,
                            ok=False,
                            errors=["STATE.md is out of sync with state.json"],
                            counts={"errors": 1, "warnings": 0},
                        ),
                        exit_code=1,
                    )
                return outcome_for_payload(validate_payload(pid))

            adapter = make_adapter(root, clock=clock, runner=StubRunner(transient_then_repaired))
            transient = adapter.validate(info.project_id)
            self.assertTrue(transient.ok)
            self.assertTrue(transient.degraded)
            self.assertIsNone(transient.error_code)
            self.assertEqual(transient.status_code, 200)
            self.assertFalse(transient.meta["cacheable"])
            self.assertEqual(transient.meta["cache_status"], "miss")
            self.assertTrue(transient.meta["spawned"])
            self.assertEqual(adapter.spawn_count, 1)
            self.assertTrue(
                any("STATE.md is out of sync" in e for e in transient.validation["errors"])
            )

            # Same revision/fingerprint inside debounce/TTL: repaired canonical
            # result is observed on the next request, never a debounced transient.
            repaired = adapter.validate(info.project_id)
            self.assertTrue(repaired.ok, repaired.error_message)
            self.assertFalse(repaired.degraded)
            self.assertTrue(repaired.validation["ok"])
            self.assertTrue(repaired.meta["cacheable"])
            self.assertEqual(repaired.meta["cache_status"], "miss")
            self.assertEqual(repaired.meta["debounced"], False)
            self.assertEqual(adapter.spawn_count, 2)

            hit = adapter.validate(info.project_id)
            self.assertEqual(hit.meta["cache_status"], "hit")
            self.assertTrue(hit.validation["ok"])
            self.assertEqual(adapter.spawn_count, 2)

    def test_fingerprint_invalidation_on_state_config_agent_plugin_opencode_changes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            clock = MutableClock()
            adapter = make_adapter(root, clock=clock)
            first = adapter.status(info.project_id)
            self.assertTrue(first.ok, first.error_message)
            self.assertEqual(adapter.spawn_count, 1)
            previous_fp = first.meta["fingerprint"]
            state_revision = first.meta["revision"]
            self.assertEqual(adapter.status(info.project_id).meta["cache_status"], "hit")
            self.assertEqual(adapter.spawn_count, 1)
            self.assertEqual(adapter.status(info.project_id).meta["cache_status"], "hit")

            assert info.state_path is not None
            assert info.config_path is not None
            assert info.root is not None

            # 1) State content revision change.
            state_bytes = info.state_path.read_bytes()
            info.state_path.write_bytes(state_bytes + b"\n")
            res = adapter.status(info.project_id)
            self.assertTrue(res.ok, res.error_message)
            self.assertTrue(res.meta["spawned"])
            self.assertEqual(res.meta["cache_status"], "miss")
            self.assertEqual(adapter.spawn_count, 2)
            self.assertNotEqual(res.meta["revision"], state_revision)
            self.assertEqual(res.meta["fingerprint"], previous_fp)
            state_revision = res.meta["revision"]
            state_bytes = info.state_path.read_bytes()

            # 2) Fingerprint input changes without any state.json change.
            changes: list[tuple[str, Path]] = [
                ("project-config", info.config_path),
                ("root-config", root / "orchestration" / "config.json"),
                ("catalog", root / "orchestration" / "agent-catalog.json"),
                ("agent-definition", root / ".opencode" / "agents" / "backend-engineer.md"),
                ("plugin", root / ".opencode" / "plugins" / "model-lock.ts"),
                ("opencode-json", root / "opencode.json"),
            ]
            expected_spawns = 2
            for name, path in changes:
                with self.subTest(change=name):
                    path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
                    self.assertEqual(info.state_path.read_bytes(), state_bytes)
                    result = adapter.status(info.project_id)
                    expected_spawns += 1
                    self.assertEqual(adapter.spawn_count, expected_spawns)
                    self.assertTrue(result.ok, f"{name}: {result.error_message}")
                    self.assertTrue(result.meta["spawned"])
                    self.assertEqual(result.meta["cache_status"], "miss")
                    self.assertEqual(result.meta["revision"], state_revision)
                    self.assertNotEqual(result.meta["fingerprint"], previous_fp)
                    previous_fp = result.meta["fingerprint"]

    def test_symlink_fingerprint_inputs_rejected_safely_without_spawn(self) -> None:
        variants = (
            ("symlink-agent", "agent"),
            ("symlink-plugin", "plugin"),
            ("symlink-opencode-json", "opencode"),
        )
        for variant, label in variants:
            with self.subTest(variant=variant):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    info = fixtures.build_variant_root(root, variant)
                    with self.assertRaises(paths.PathValidationError) as caught:
                        orchctl_adapter.compute_input_fingerprint(root, info.project_id)
                    self.assertEqual(caught.exception.code, "symlink_rejected")
                    runner = StubRunner(payload_runner)
                    adapter = make_adapter(root, runner=runner)
                    result = adapter.status(info.project_id)
                    self.assertFalse(result.ok)
                    self.assertTrue(result.degraded)
                    self.assertEqual(result.error_code, "engine_degraded")
                    self.assertEqual(result.status_code, 503)
                    self.assertEqual(result.details["reason"], "symlink_rejected")
                    self.assertFalse(result.meta["spawned"])
                    self.assertEqual(adapter.spawn_count, 0)
                    self.assertEqual(runner.calls, [])
                    serialized = json.dumps(result.as_dict())
                    self.assertNotIn(str(root), serialized)
                    self.assertNotIn("outside-", serialized)


class PostInvocationVerificationTests(unittest.TestCase):
    def test_state_mutation_during_subprocess_retries_under_new_revision(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            assert info.state_path is not None
            clock = MutableClock()
            rev0, fp0 = observe_inputs(root, info.project_id)
            calls = {"count": 0}

            def mutate_state(call: dict[str, Any]) -> orchctl_adapter.SpawnOutcome:
                pid = call["argv"][call["argv"].index("--project") + 1]
                calls["count"] += 1
                if calls["count"] == 1:
                    # Mutate canonical state.json while the subprocess is "running"
                    # then return a payload produced from the stale pre-change state.
                    info.state_path.write_bytes(info.state_path.read_bytes() + b"\n")
                    return outcome_for_payload(status_payload(pid, current_wave="W-STALE"))
                return outcome_for_payload(status_payload(pid, current_wave="W-REFRESHED"))

            runner = StubRunner(mutate_state)
            adapter = make_adapter(root, clock=clock, runner=runner)
            result = adapter.status(info.project_id)
            rev1, fp1 = observe_inputs(root, info.project_id)
            self.assertNotEqual(rev1, rev0)
            self.assertEqual(fp1, fp0)
            self.assertTrue(result.ok, result.error_message)
            self.assertFalse(result.degraded)
            self.assertEqual(result.meta["revision"], rev1)
            self.assertEqual(result.meta["fingerprint"], fp1)
            self.assertEqual(result.meta["cache_status"], "miss")
            self.assertTrue(result.meta["spawned"])
            self.assertEqual(result.data["current_wave"], "W-REFRESHED")
            self.assertEqual(adapter.spawn_count, 2)
            self.assertEqual(calls["count"], 2)

            old_key = (info.project_id, "status", rev0, fp0)
            new_key = (info.project_id, "status", rev1, fp1)
            self.assertNotIn(old_key, adapter._cache)
            self.assertNotIn(old_key, adapter._last_attempts)
            self.assertIn(new_key, adapter._cache)

            # Subsequent cache hits are keyed to verified inputs only and never
            # return the discarded stale payload.
            hit = adapter.status(info.project_id)
            self.assertEqual(hit.meta["cache_status"], "hit")
            self.assertEqual(adapter.spawn_count, 2)
            self.assertEqual(hit.meta["revision"], rev1)
            self.assertEqual(hit.meta["fingerprint"], fp1)
            self.assertEqual(hit.data["current_wave"], "W-REFRESHED")

    def test_fingerprint_input_mutation_during_subprocess_retries_under_new_fingerprint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            clock = MutableClock()
            rev0, fp0 = observe_inputs(root, info.project_id)
            root_config = root / "orchestration" / "config.json"
            calls = {"count": 0}

            def mutate_fingerprint_input(call: dict[str, Any]) -> orchctl_adapter.SpawnOutcome:
                pid = call["argv"][call["argv"].index("--project") + 1]
                calls["count"] += 1
                if calls["count"] == 1:
                    # Mutate a fingerprinted input (root orchestration/config.json)
                    # while state.json stays unchanged.
                    root_config.write_bytes(root_config.read_bytes() + b"\n")
                    return outcome_for_payload(status_payload(pid, current_wave="W-STALE"))
                return outcome_for_payload(status_payload(pid, current_wave="W-REFRESHED"))

            runner = StubRunner(mutate_fingerprint_input)
            adapter = make_adapter(root, clock=clock, runner=runner)
            result = adapter.status(info.project_id)
            rev1, fp1 = observe_inputs(root, info.project_id)
            self.assertEqual(rev1, rev0)
            self.assertNotEqual(fp1, fp0)
            self.assertTrue(result.ok, result.error_message)
            self.assertFalse(result.degraded)
            self.assertEqual(result.meta["revision"], rev1)
            self.assertEqual(result.meta["fingerprint"], fp1)
            self.assertEqual(result.meta["cache_status"], "miss")
            self.assertFalse(result.meta["debounced"])
            self.assertEqual(result.data["current_wave"], "W-REFRESHED")
            self.assertEqual(adapter.spawn_count, 2)
            self.assertEqual(calls["count"], 2)

            old_key = (info.project_id, "status", rev0, fp0)
            new_key = (info.project_id, "status", rev0, fp1)
            self.assertNotIn(old_key, adapter._cache)
            self.assertNotIn(old_key, adapter._last_attempts)
            self.assertIn(new_key, adapter._cache)

            hit = adapter.status(info.project_id)
            self.assertEqual(hit.meta["cache_status"], "hit")
            self.assertEqual(adapter.spawn_count, 2)
            self.assertEqual(hit.meta["revision"], rev1)
            self.assertEqual(hit.meta["fingerprint"], fp1)
            self.assertEqual(hit.data["current_wave"], "W-REFRESHED")

    def test_persistent_input_change_returns_non_cached_structured_transient_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            assert info.state_path is not None
            clock = MutableClock()

            def mutate_every_call(call: dict[str, Any]) -> orchctl_adapter.SpawnOutcome:
                pid = call["argv"][call["argv"].index("--project") + 1]
                info.state_path.write_bytes(info.state_path.read_bytes() + b"\n")
                return outcome_for_payload(status_payload(pid, current_wave="W-MIXED"))

            runner = StubRunner(mutate_every_call)
            adapter = make_adapter(root, clock=clock, runner=runner)
            first = adapter.status(info.project_id)
            self.assertFalse(first.ok)
            self.assertTrue(first.degraded)
            self.assertEqual(first.error_code, "engine_degraded")
            self.assertEqual(first.status_code, 503)
            self.assertIsNone(first.data)
            self.assertFalse(first.meta["cacheable"])
            self.assertIsNone(first.meta["revision"])
            self.assertIsNone(first.meta["fingerprint"])
            self.assertTrue(first.meta["spawned"])
            self.assertEqual(first.details["reason"], "input_changed_during_invocation")
            self.assertEqual(adapter.spawn_count, 2)
            self.assertEqual(len(runner.calls), 2)
            self.assertEqual(len(adapter._cache), 0)
            self.assertEqual(len(adapter._last_attempts), 0)
            self.assertNotIn(str(root), json.dumps(first.as_dict()))

            # The transient failure is neither TTL-cached nor debounce-reused; the
            # next request must spawn fresh bounded attempts and still return a
            # non-cached structured failure with no mixed payload.
            second = adapter.status(info.project_id)
            self.assertFalse(second.ok)
            self.assertTrue(second.degraded)
            self.assertEqual(second.error_code, "engine_degraded")
            self.assertEqual(second.status_code, 503)
            self.assertIsNone(second.data)
            self.assertFalse(second.meta["cacheable"])
            self.assertFalse(second.meta["debounced"])
            self.assertEqual(adapter.spawn_count, 4)
            self.assertEqual(len(adapter._cache), 0)

    def test_post_invocation_input_reverification_failure_is_non_cached_503(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            assert info.config_path is not None
            clock = MutableClock()
            outside = root / "outside-config.json"
            outside.write_text("{}\n", encoding="utf-8")
            calls = {"count": 0}

            def make_input_unsafe(call: dict[str, Any]) -> orchctl_adapter.SpawnOutcome:
                pid = call["argv"][call["argv"].index("--project") + 1]
                calls["count"] += 1
                info.config_path.unlink()
                info.config_path.symlink_to(outside)
                return outcome_for_payload(status_payload(pid, current_wave="W-STALE"))

            runner = StubRunner(make_input_unsafe)
            adapter = make_adapter(root, clock=clock, runner=runner)
            result = adapter.status(info.project_id)
            self.assertFalse(result.ok)
            self.assertTrue(result.degraded)
            self.assertEqual(result.error_code, "engine_degraded")
            self.assertEqual(result.status_code, 503)
            self.assertIsNone(result.data)
            self.assertEqual(result.details["reason"], "symlink_rejected")
            self.assertFalse(result.meta["cacheable"])
            self.assertIsNone(result.meta["revision"])
            self.assertIsNone(result.meta["fingerprint"])
            self.assertEqual(adapter.spawn_count, 1)
            self.assertEqual(calls["count"], 1)
            self.assertEqual(len(adapter._cache), 0)
            self.assertNotIn(str(root), json.dumps(result.as_dict()))


class ParityTests(unittest.TestCase):
    def _direct_status(self, root: Path, project_id: str) -> dict[str, Any]:
        env = orchctl_adapter.sanitized_subprocess_env()
        proc = orchctl_adapter.subprocess.run(
            [
                "python3",
                "-B",
                "orchestration/orchctl.py",
                "--project",
                project_id,
                "status",
            ],
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def test_model_consistency_parity_with_direct_copied_orchctl_status(self) -> None:
        for variant in ("healthy", "open-model-violation"):
            with self.subTest(variant=variant):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    info = fixtures.build_variant_root(root, variant)
                    direct = self._direct_status(root, info.project_id)
                    adapter = make_adapter(root)
                    result = adapter.status(info.project_id)
                    self.assertTrue(result.ok, result.error_message)
                    expected = redaction.redact(direct, data_root=root)
                    self.assertEqual(result.data["project_id"], expected["project_id"])
                    self.assertEqual(result.data["stage"], expected["stage"])
                    self.assertEqual(result.data["model_lock"], expected["model_lock"])
                    self.assertEqual(
                        result.data["model_consistency"],
                        expected["model_consistency"],
                    )
                    self.assertEqual(result.data["next_actions"], expected["next_actions"])
                    serialized = json.dumps(result.as_dict())
                    self.assertNotIn("plugin_token_sha256", serialized)
                    self.assertNotIn(".opencode/plugins/.runtime-token", serialized)
                    self.assertNotIn("ses_fixture_child_in_progress", serialized)
                    if variant == "open-model-violation":
                        self.assertTrue(result.degraded)
                        self.assertFalse(result.meta["cacheable"])


class ConcurrencyTests(unittest.TestCase):
    def test_semaphore_caps_concurrency_at_two_and_returns_structured_503(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_twenty_projects_root(root)
            project_ids = list(info.extra["project_ids"])
            self.assertEqual(len(project_ids), 20)

            lock = threading.Lock()
            state = {
                "active": 0,
                "max_active": 0,
                "entered": 0,
                "calls": 0,
            }
            both_entered = threading.Event()
            release = threading.Event()

            def blocking_runner(
                argv: list[str],
                *,
                cwd: Any,
                env: Any,
                deadline_seconds: float,
                max_output_bytes: int,
            ) -> orchctl_adapter.SpawnOutcome:
                pid = argv[argv.index("--project") + 1]
                with lock:
                    state["calls"] += 1
                    state["active"] += 1
                    state["entered"] += 1
                    state["max_active"] = max(state["max_active"], state["active"])
                    if state["entered"] >= 2:
                        both_entered.set()
                release.wait(timeout=5.0)
                with lock:
                    state["active"] -= 1
                return outcome_for_payload(status_payload(pid))

            adapter = make_adapter(root, runner=blocking_runner)
            executor = concurrent.futures.ThreadPoolExecutor(max_workers=20)
            try:
                futures = [executor.submit(adapter.status, pid) for pid in project_ids]
                self.assertTrue(both_entered.wait(timeout=5.0))
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    done = sum(1 for future in futures if future.done())
                    if done >= 18:
                        break
                    time.sleep(0.01)
                self.assertGreaterEqual(sum(1 for f in futures if f.done()), 18)
                release.set()
                results = [future.result(timeout=5.0) for future in futures]
            finally:
                release.set()
                executor.shutdown(wait=True, cancel_futures=True)

            self.assertEqual(state["calls"], 2)
            self.assertEqual(adapter.spawn_count, 2)
            self.assertEqual(state["max_active"], 2)
            self.assertLessEqual(state["max_active"], 2)
            ok_results = [r for r in results if r.ok]
            saturated = [r for r in results if not r.ok]
            self.assertEqual(len(ok_results), 2)
            self.assertEqual(len(saturated), 18)
            for result in saturated:
                self.assertEqual(result.error_code, "service_unavailable")
                self.assertEqual(result.status_code, 503)
                self.assertTrue(result.degraded)
                self.assertFalse(result.meta["spawned"])
                self.assertEqual(result.meta["cache_status"], "saturated")
                self.assertEqual(result.details["reason"], "semaphore_saturated")

    def test_single_flight_same_cache_key_spawns_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            entered = threading.Event()
            release = threading.Event()
            start_barrier = threading.Barrier(10)
            calls = {"count": 0}
            calls_lock = threading.Lock()

            def slow_runner(
                argv: list[str],
                *,
                cwd: Any,
                env: Any,
                deadline_seconds: float,
                max_output_bytes: int,
            ) -> orchctl_adapter.SpawnOutcome:
                pid = argv[argv.index("--project") + 1]
                with calls_lock:
                    calls["count"] += 1
                entered.set()
                release.wait(timeout=5.0)
                return outcome_for_payload(status_payload(pid))

            adapter = make_adapter(root, runner=slow_runner)

            def worker() -> orchctl_adapter.AdapterResult:
                start_barrier.wait(timeout=5.0)
                return adapter.status(info.project_id)

            executor = concurrent.futures.ThreadPoolExecutor(max_workers=10)
            try:
                futures = [executor.submit(worker) for _ in range(10)]
                self.assertTrue(entered.wait(timeout=5.0))
                time.sleep(0.3)
                release.set()
                results = [future.result(timeout=5.0) for future in futures]
            finally:
                release.set()
                executor.shutdown(wait=True, cancel_futures=True)

            self.assertEqual(calls["count"], 1)
            self.assertEqual(adapter.spawn_count, 1)
            self.assertTrue(all(r.ok for r in results))
            self.assertTrue(all(r.data["project_id"] == info.project_id for r in results))
            single_flight = [r for r in results if r.meta.get("single_flight")]
            self.assertGreaterEqual(len(single_flight), 1)
            for result in single_flight:
                self.assertFalse(result.meta["spawned"])
                self.assertEqual(result.meta["cache_status"], "single_flight")


if __name__ == "__main__":
    unittest.main()
