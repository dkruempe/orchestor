"""Phase 2 concurrency, atomic-snapshot, worker/shutdown and signal tests (T-021).

Runs a real loopback ``dashboard.http.create_server`` against an isolated
temporary root while a mutator atomically alternates two complete canonical
states:

* Concurrent API responses (projects list, activity, delegations, agents) and
  SSE events always describe one complete old-or-new canonical snapshot with a
  matching revision; mixed data, duplicate consecutive revisions, duplicate
  sequence numbers and unhandled 500 errors are rejected.
* Worker/connection cap saturation returns structured 503 and releases every
  worker thread; server shutdown releases SSE pollers, active workers and the
  listening socket cleanly.
* SIGINT/SIGTERM handlers and ``run_server`` shut down cleanly, restoring
  previous handlers, with no leaked threads or listening socket.
* Temporary state mutations and concurrent reads leave the real repository
  untouched: an in-process audit-hook write guard rejects and records any
  write-capable operation targeting the real repository root outside allowed
  temporary roots (including real ``.autonomous`` trees and new files), while a
  fixed non-secret production-file snapshot verifies the allowlisted dashboard
  files are unchanged.  External-process writes are not observed by the guard.

No real repository state is modified; all fixtures, state changes and servers
live in temporary directories.  The snapshot/write-guard helpers never read,
stat or modify real ``.autonomous`` state, ``.runtime-token`` or other secret
paths; the shared fixture builder copies only non-secret orchestration/agent/
plugin/config source read-only into temporary roots.
"""
from __future__ import annotations

import atexit
import builtins
import copy
import hashlib
import http.client
import importlib.util
import io
import json
import os
import re
import signal
import socket
import stat
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any
from unittest import mock

# Restricted test shells may reject `PYTHONDONTWRITEBYTECODE=1 python3 -B`;
# stop this process from writing bytecode for the remaining dashboard imports
# and remove only caches created for dashboard modules loaded in this process.
sys.dont_write_bytecode = True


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
_DASHBOARD_PACKAGE_DIR = Path(__file__).resolve().parents[1]


def _remove_generated_bytecode() -> None:
    """Remove only bytecode caches for dashboard modules loaded by this process."""
    cache_dirs: set[Path] = set()
    for module in list(sys.modules.values()):
        module_file = getattr(module, "__file__", None)
        if not isinstance(module_file, str) or not module_file:
            continue
        source = Path(module_file)
        try:
            resolved = source.resolve()
        except OSError:
            continue
        if not resolved.is_relative_to(_DASHBOARD_PACKAGE_DIR):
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
                if candidate.stat().st_mtime_ns < _PROCESS_START_NS:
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


atexit.register(_remove_generated_bytecode)

from dashboard import http as http_module  # noqa: E402
from dashboard import server as server_module  # noqa: E402
from dashboard import sse, store  # noqa: E402
from dashboard.config import (  # noqa: E402
    DashboardConfig,
    SECURITY_HEADERS,
)
from dashboard.tests import fixtures  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXED_NOW = datetime(2026, 12, 30, 12, 5, 0, tzinfo=timezone.utc)
REVISION_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
SNAPSHOT_MARKER = " SNAPSHOT-MARKER-B"

# Race-safe allowlist of fixed, non-secret production source/config/fixture
# files.  The snapshot helper never walks, stats or reads the real repository
# `.autonomous/**` (mutable orchestration state, REVIEWS/RESULTS),
# `.runtime-token` or any other secret path; the shared fixture builder copies
# only non-secret orchestration/agent/plugin/config source into temp roots.
STABLE_REPOSITORY_PATHS = (
    "dashboard/config.py",
    "dashboard/http.py",
    "dashboard/paths.py",
    "dashboard/server.py",
    "dashboard/sse.py",
    "dashboard/store.py",
    "dashboard/tests/fixtures.py",
)
FORBIDDEN_SNAPSHOT_PARTS = frozenset({".opencode", ".autonomous", ".git"})
FORBIDDEN_SNAPSHOT_PREFIXES = (".runtime-token", ".env")


def _validated_snapshot_rel(rel: str) -> PurePosixPath:
    path = PurePosixPath(rel)
    parts = path.parts
    if not parts or path.is_absolute() or ".." in parts or parts[0] != "dashboard":
        raise AssertionError(f"snapshot path outside stable dashboard allowlist: {rel!r}")
    for part in parts:
        if part in FORBIDDEN_SNAPSHOT_PARTS or part.startswith(FORBIDDEN_SNAPSHOT_PREFIXES):
            raise AssertionError(f"snapshot path targets forbidden secret/mutable root: {rel!r}")
    return path


def snapshot_stable_repository(root: Path) -> dict[str, tuple[Any, ...]]:
    """Snapshot fixed non-secret production files (race-safe; never `.autonomous`)."""
    root = Path(root)
    result: dict[str, tuple[Any, ...]] = {}
    for rel_entry in STABLE_REPOSITORY_PATHS:
        rel = _validated_snapshot_rel(rel_entry)
        path = root / Path(*rel.parts)
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode):
            result[rel_entry] = ("symlink", os.readlink(path))
        elif stat.S_ISREG(st.st_mode):
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            result[rel_entry] = ("file", digest, stat.S_IMODE(st.st_mode))
        else:
            raise AssertionError(f"stable snapshot path is not a regular file: {rel_entry!r}")
    return result


def wait_until(predicate: Any, timeout: float = 3.0, interval: float = 0.01) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


def fingerprint_tree(root: Path) -> dict[str, tuple[Any, ...]]:
    """Content+metadata snapshot for isolated temporary roots only.

    Refuses any root equal to, under, or containing the real repository root
    (including the mutable/secret ``.autonomous``/``.opencode`` trees) so
    callers can only snapshot temporary/explicitly isolated roots and cannot
    race concurrent orchestration/review writes.  The refusal is lexical first,
    so refused repository paths are never stat'ed.
    """
    root = Path(root)
    repo_root = Path(os.path.abspath(REPO_ROOT))
    lexical = Path(os.path.abspath(root))
    if (
        lexical == repo_root
        or lexical.is_relative_to(repo_root)
        or repo_root.is_relative_to(lexical)
    ):
        raise AssertionError(
            f"whole-tree snapshot refused for real repository path: {root}"
        )
    resolved = root.resolve()
    if (
        resolved == repo_root
        or resolved.is_relative_to(repo_root)
        or repo_root.is_relative_to(resolved)
    ):
        raise AssertionError(
            f"whole-tree snapshot refused for real repository path: {root}"
        )
    result: dict[str, tuple[Any, ...]] = {}
    if not root.exists():
        return result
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


class RepositoryWriteBlocked(PermissionError):
    """Raised when guarded in-process code attempts to mutate the repository."""


class RepositoryWriteGuard:
    """Process-wide audit-hook guard that blocks real-repository writes.

    While active, every thread in this process is checked.  Any write-capable
    operation targeting a path under the real repository root is rejected
    before the underlying filesystem call runs unless the lexically normalized
    target is under an allowed temporary root.  The guard uses pure lexical
    path comparison, never reads or stats ``.opencode``/``.autonomous`` paths,
    and never observes writes made by other processes.
    """

    def __init__(self, allowed_roots: tuple[Path, ...] = ()) -> None:
        self._repo_root = os.path.normpath(os.path.abspath(REPO_ROOT))
        roots = [Path(tempfile.gettempdir()), *allowed_roots]
        self._allowed_roots = tuple(
            sorted({os.path.normpath(os.path.abspath(Path(root))) for root in roots})
        )
        self._violations: list[tuple[str, str]] = []
        self._lock = threading.Lock()
        self._previous: RepositoryWriteGuard | None = None

    @staticmethod
    def _within(candidate: str, root: str) -> bool:
        if root == os.sep:
            return True
        return candidate == root or candidate.startswith(root + os.sep)

    def _normalize_target(self, path: Any, dir_fd: Any = None) -> str | None:
        if isinstance(path, int):
            return None
        try:
            raw = os.fspath(path)
        except TypeError:
            return None
        if isinstance(raw, bytes):
            raw = os.fsdecode(raw)
        if not isinstance(raw, str) or not raw:
            return None
        if not os.path.isabs(raw):
            base: str | None = None
            if isinstance(dir_fd, int):
                try:
                    base = os.readlink(f"/proc/self/fd/{dir_fd}")
                except OSError:
                    base = None
            if base is None:
                base = os.getcwd()
            raw = os.path.join(base, raw)
        return os.path.normpath(os.path.abspath(raw))

    def check_path(self, operation: str, path: Any, *, dir_fd: Any = None) -> None:
        candidate = self._normalize_target(path, dir_fd)
        if candidate is None:
            return
        if any(self._within(candidate, root) for root in self._allowed_roots):
            return
        if not self._within(candidate, self._repo_root):
            return
        with self._lock:
            self._violations.append((operation, candidate))
        raise RepositoryWriteBlocked(
            f"repository write blocked: {operation} target={candidate}"
        )

    @property
    def violations(self) -> list[tuple[str, str]]:
        with self._lock:
            return list(self._violations)

    def __enter__(self) -> "RepositoryWriteGuard":
        global _ACTIVE_WRITE_GUARD
        _install_write_guard_hook()
        with _WRITE_GUARD_SWITCH_LOCK:
            self._previous = _ACTIVE_WRITE_GUARD
            _ACTIVE_WRITE_GUARD = self
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        global _ACTIVE_WRITE_GUARD
        with _WRITE_GUARD_SWITCH_LOCK:
            if _ACTIVE_WRITE_GUARD is self:
                _ACTIVE_WRITE_GUARD = self._previous
            self._previous = None
        return False


_ACTIVE_WRITE_GUARD: RepositoryWriteGuard | None = None
_WRITE_GUARD_HOOK_INSTALLED = False
_WRITE_GUARD_SWITCH_LOCK = threading.Lock()
_WRITE_OPEN_FLAGS = (
    getattr(os, "O_WRONLY", 0)
    | getattr(os, "O_RDWR", 0)
    | getattr(os, "O_CREAT", 0)
    | getattr(os, "O_TRUNC", 0)
    | getattr(os, "O_APPEND", 0)
)
_WRITE_MODE_CHARS = frozenset("wax+")


def _write_open_is_mutable(mode: Any, flags: Any) -> bool:
    if isinstance(mode, str) and any(char in _WRITE_MODE_CHARS for char in mode):
        return True
    if isinstance(flags, int) and flags & _WRITE_OPEN_FLAGS:
        return True
    return False


def _audit_write_guard(event: str, args: tuple[Any, ...]) -> None:
    guard = _ACTIVE_WRITE_GUARD
    if guard is None:
        return
    if event == "open":
        if len(args) >= 3 and _write_open_is_mutable(args[1], args[2]):
            guard.check_path("open", args[0])
        return
    if event in ("os.rename", "os.replace"):
        if len(args) >= 2:
            guard.check_path(event, args[0], dir_fd=args[2] if len(args) > 2 else None)
            guard.check_path(event, args[1], dir_fd=args[3] if len(args) > 3 else None)
        return
    if event in ("os.remove", "os.unlink"):
        if args:
            guard.check_path(event, args[0], dir_fd=args[1] if len(args) > 1 else None)
        return
    if event == "os.rmdir":
        if args:
            guard.check_path(event, args[0], dir_fd=args[1] if len(args) > 1 else None)
        return
    if event == "os.mkdir":
        if args:
            guard.check_path(event, args[0], dir_fd=args[2] if len(args) > 2 else None)
        return
    if event == "os.chmod":
        if args:
            guard.check_path(event, args[0], dir_fd=args[2] if len(args) > 2 else None)
        return
    if event == "os.chown":
        if args:
            guard.check_path(event, args[0], dir_fd=args[3] if len(args) > 3 else None)
        return
    if event == "os.utime":
        if args:
            guard.check_path(event, args[0], dir_fd=args[3] if len(args) > 3 else None)
        return
    if event == "os.truncate":
        if args:
            guard.check_path(event, args[0])
        return
    if event == "os.symlink":
        if len(args) >= 2:
            guard.check_path(event, args[1], dir_fd=args[2] if len(args) > 2 else None)
        return
    if event == "os.link":
        if len(args) >= 2:
            guard.check_path(event, args[0], dir_fd=args[2] if len(args) > 2 else None)
            guard.check_path(event, args[1], dir_fd=args[3] if len(args) > 3 else None)
        return
    if event in ("shutil.rmtree", "os.mknod"):
        if args:
            guard.check_path(event, args[0])
        return


def _install_write_guard_hook() -> None:
    global _WRITE_GUARD_HOOK_INSTALLED
    if _WRITE_GUARD_HOOK_INSTALLED:
        return
    with _WRITE_GUARD_SWITCH_LOCK:
        if not _WRITE_GUARD_HOOK_INSTALLED:
            sys.addaudithook(_audit_write_guard)
            _WRITE_GUARD_HOOK_INSTALLED = True


def build_request(method: str, target: str, host: str) -> bytes:
    return (
        f"{method} {target} HTTP/1.1\r\n"
        f"Host: {host}\r\n"
        "\r\n"
    ).encode("latin-1")


def parse_head(head: bytes) -> tuple[int, dict[str, str]]:
    lines = head.decode("latin-1").split("\r\n")
    status = int(lines[0].split(" ")[1])
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if not line:
            continue
        name, _sep, value = line.partition(":")
        key = name.lower().strip()
        value = value.strip()
        if key in headers:
            headers[key] = headers[key] + ", " + value
        else:
            headers[key] = value
    return status, headers


def raw_exchange(port: int, payload: bytes, *, timeout: float = 4.0) -> bytes:
    sock = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    try:
        sock.sendall(payload)
        sock.settimeout(timeout)
        chunks: list[bytes] = []
        while True:
            try:
                chunk = sock.recv(65536)
            except socket.timeout:
                break
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        sock.close()


def http_get(port: int, path: str, *, timeout: float = 6.0) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("GET", path)
        response = conn.getresponse()
        body = response.read()
        headers: dict[str, str] = {}
        for name, value in response.getheaders():
            key = name.lower()
            if key in headers:
                headers[key] = headers[key] + ", " + value
            else:
                headers[key] = value
        return response.status, headers, body
    finally:
        conn.close()


def parse_sse_frame(frame: bytes | str) -> dict[str, Any]:
    text = frame.decode("utf-8") if isinstance(frame, bytes) else str(frame)
    assert text.endswith("\n\n"), repr(text)
    parsed: dict[str, Any] = {"data": None, "comments": []}
    data_lines: list[str] = []
    for line in text[:-2].split("\n"):
        if line.startswith(":"):
            parsed["comments"].append(line)
            continue
        name, sep, value = line.partition(":")
        assert sep == ":", line
        if value.startswith(" "):
            value = value[1:]
        if name == "data":
            data_lines.append(value)
        else:
            parsed[name] = value
    if data_lines:
        parsed["data"] = json.loads("\n".join(data_lines))
    parsed["raw"] = text
    return parsed


class SseReader:
    """Minimal loopback SSE reader for the concurrency tests."""

    def __init__(self, port: int, project_id: str, *, timeout: float = 4.0) -> None:
        self.timeout = timeout
        self._buf = bytearray()
        self._eof = False
        payload = build_request(
            "GET",
            f"/api/projects/{project_id}/events",
            f"127.0.0.1:{port}",
        )
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=timeout)
        self.sock.sendall(payload)
        marker = b"\r\n\r\n"
        deadline = time.monotonic() + timeout
        while marker not in self._buf:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("timed out waiting for SSE headers")
            self.sock.settimeout(remaining)
            try:
                chunk = self.sock.recv(4096)
            except socket.timeout:
                raise TimeoutError("timed out waiting for SSE headers") from None
            if not chunk:
                self._eof = True
                break
            self._buf.extend(chunk)
        if marker not in self._buf:
            raise AssertionError("SSE closed before headers")
        index = self._buf.index(marker)
        head = bytes(self._buf[:index])
        del self._buf[: index + len(marker)]
        self.status, self.headers = parse_head(head)

    def read_frame(self, *, timeout: float = 3.0) -> dict[str, Any] | None:
        deadline = time.monotonic() + timeout
        while True:
            marker = b"\n\n"
            if marker in self._buf:
                index = self._buf.index(marker)
                frame = bytes(self._buf[: index + 2])
                del self._buf[: index + 2]
                return parse_sse_frame(frame)
            if self._eof:
                return None
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            self.sock.settimeout(remaining)
            try:
                chunk = self.sock.recv(4096)
            except socket.timeout:
                return None
            except OSError:
                return None
            if not chunk:
                self._eof = True
                return None
            self._buf.extend(chunk)

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


class ServerHandle:
    def __init__(
        self,
        config: DashboardConfig,
        server: Any,
        thread: threading.Thread,
        logs: io.StringIO,
    ) -> None:
        self.config = config
        self.server = server
        self.thread = thread
        self.logs = logs
        self._stopped = False

    def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        try:
            self.server.shutdown()
        except Exception:
            pass
        try:
            self.thread.join(timeout=5.0)
        except Exception:
            pass
        try:
            self.server.server_close()
        except Exception:
            pass


class ConcurrencyBase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="dash-concurrency-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.static_root = self.root / "dashboard" / "static"
        (self.static_root / "assets").mkdir(parents=True, exist_ok=True)
        (self.static_root / "index.html").write_text(
            "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            "<title>Concurrency</title></head><body><main><h1>Concurrency</h1>"
            "</main></body></html>\n",
            encoding="utf-8",
        )
        self.info = fixtures.build_healthy_root(
            self.root,
            "concurrent-project",
            task_count=10,
            wave_count=2,
            event_count=30,
        )
        self.project_id = self.info.project_id

    def start_server(
        self,
        *,
        broker_kwargs: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> ServerHandle:
        config = DashboardConfig(
            data_root=self.root,
            static_root=self.static_root,
            port=0,
        )
        broker = None
        if broker_kwargs is not None:
            broker = sse.SseBroker(config, **broker_kwargs)
        logs = io.StringIO()
        kwargs.setdefault("read_timeout", 2.0)
        kwargs.setdefault("write_timeout", 2.0)
        server = http_module.create_server(
            config, broker=broker, log_stream=logs, **kwargs
        )
        thread = threading.Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.02},
            name=f"test-concurrency-serve-{id(server)}",
            daemon=True,
        )
        thread.start()
        handle = ServerHandle(config, server, thread, logs)
        self.addCleanup(handle.stop)
        return handle

    def assert_cleanup(self, handle: ServerHandle) -> None:
        broker = handle.server.broker
        self.assertTrue(
            wait_until(lambda: broker.connection_count(self.project_id) == 0, timeout=5.0)
        )
        self.assertTrue(wait_until(lambda: broker.poller_count() == 0, timeout=5.0))
        self.assertTrue(handle.server.wait_for_idle(timeout=5.0))
        self.assertTrue(
            wait_until(
                lambda: not [
                    thread
                    for thread in threading.enumerate()
                    if thread.is_alive()
                    and (
                        thread.name.startswith("dashboard-http-worker-")
                        or thread.name.startswith("dashboard-sse-poller-")
                    )
                ],
                timeout=4.0,
            )
        )


class AtomicSnapshotConcurrencyTests(ConcurrencyBase):
    def _build_states(self) -> dict[str, Any]:
        assert self.info.state_path is not None
        bytes_a = self.info.state_path.read_bytes()
        state_a = json.loads(bytes_a.decode("utf-8"))
        state_b = copy.deepcopy(state_a)
        state_b["updated_at"] = "2026-12-30T12:45:00+00:00"
        state_b["idea"] = state_a["idea"] + SNAPSHOT_MARKER
        state_b["history"].append(
            {
                "at": "2026-12-30T12:45:00+00:00",
                "event": "concurrency_marker",
                "details": {"marker": "B"},
            }
        )
        bytes_b = fixtures.json_text(state_b).encode("utf-8")
        return {
            "state_a": state_a,
            "state_b": state_b,
            "bytes_a": bytes_a,
            "bytes_b": bytes_b,
            "rev_a": store.compute_revision(bytes_a),
            "rev_b": store.compute_revision(bytes_b),
        }

    def _assert_projects_envelope(self, envelope: dict[str, Any], revision: str, states: dict[str, Any]) -> None:
        self.assertEqual(
            set(envelope.keys()), {"ok", "data", "error", "generated_at", "revision"}
        )
        self.assertIs(envelope["ok"], True)
        self.assertIsNone(envelope["error"])
        self.assertIsNone(envelope["revision"])
        entries = [
            entry
            for entry in envelope["data"]["projects"]
            if entry["project_id"] == self.project_id
        ]
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual(entry["revision"], revision)
        self.assertRegex(entry["revision"], REVISION_RE)
        state = states["state_b"] if revision == states["rev_b"] else states["state_a"]
        self.assertEqual(entry["updated_at"], state["updated_at"])
        summary_text = f"{entry.get('title') or ''} {entry.get('idea_summary') or ''}"
        if revision == states["rev_b"]:
            self.assertIn(SNAPSHOT_MARKER.strip(), summary_text)
            self.assertNotEqual(entry["updated_at"], states["state_a"]["updated_at"])
        else:
            self.assertNotIn(SNAPSHOT_MARKER.strip(), summary_text)
            self.assertEqual(entry["updated_at"], states["state_a"]["updated_at"])

    def _assert_activity_envelope(self, envelope: dict[str, Any], revision: str, states: dict[str, Any]) -> None:
        self.assertIs(envelope["ok"], True)
        self.assertEqual(envelope["revision"], revision)
        data = envelope["data"]
        self.assertEqual(data["project_id"], self.project_id)
        self.assertEqual(data["order"], "newest_first")
        state = states["state_b"] if revision == states["rev_b"] else states["state_a"]
        expected_total = len(state["history"])
        self.assertEqual(data["total_history"], expected_total)
        events = data["events"]
        self.assertEqual(data["count"], len(events))
        self.assertLessEqual(len(events), 10)
        ordinals = [event["ordinal"] for event in events]
        self.assertEqual(ordinals, sorted(ordinals, reverse=True))
        self.assertEqual(len(ordinals), len(set(ordinals)))
        if events:
            self.assertEqual(ordinals[0], expected_total - 1)
            for event in events:
                self.assertEqual(
                    set(event.keys()), {"at", "event", "details", "cursor", "ordinal"}
                )
                self.assertEqual(event["cursor"], f"h:{event['ordinal']}")
            if revision == states["rev_b"]:
                self.assertEqual(events[0]["event"], "concurrency_marker")
                self.assertEqual(events[0]["at"], "2026-12-30T12:45:00+00:00")
            else:
                self.assertNotEqual(events[0]["event"], "concurrency_marker")
        if data["has_more"]:
            self.assertEqual(data["next_before"], events[-1]["cursor"])
        else:
            self.assertIsNone(data["next_before"])

    def _assert_revision_envelope(
        self, envelope: dict[str, Any], revision: str, states: dict[str, Any], kind: str
    ) -> None:
        self.assertIs(envelope["ok"], True)
        self.assertIsNone(envelope["error"])
        self.assertEqual(envelope["revision"], revision)
        self.assertIn(revision, {states["rev_a"], states["rev_b"]})
        self.assertEqual(envelope["data"]["project_id"], self.project_id)
        if kind == "agents":
            self.assertEqual(envelope["data"]["agent_count"], 29)
            self.assertEqual(len(envelope["data"]["agents"]), 29)

    def test_concurrent_api_and_sse_observe_only_complete_atomic_snapshots(self) -> None:
        guard = self.enterContext(RepositoryWriteGuard(allowed_roots=(self.root,)))
        handle = self.start_server(broker_kwargs={"poll_interval": 0.1})
        port = handle.server.port
        pid = self.project_id
        assert self.info.state_path is not None
        state_path = self.info.state_path
        states = self._build_states()
        rev_a = states["rev_a"]
        rev_b = states["rev_b"]
        self.assertNotEqual(rev_a, rev_b)

        stream = SseReader(port, pid)
        self.addCleanup(stream.close)
        connected = stream.read_frame(timeout=2.0)
        self.assertIsNotNone(connected)
        assert connected is not None
        self.assertEqual(connected.get("event"), "connected")
        self.assertEqual(connected["data"]["project_id"], pid)
        self.assertEqual(connected["data"]["revision"], rev_a)
        epoch = connected["data"]["epoch"]

        endpoints = [
            ("/api/projects", "projects"),
            (f"/api/projects/{pid}/activity?limit=10", "activity"),
            (f"/api/projects/{pid}/delegations", "delegations"),
            (f"/api/projects/{pid}/agents", "agents"),
        ]

        def validate_response(kind: str, status: int, body: bytes, revision_expected: Any = None) -> dict[str, Any]:
            self.assertEqual(status, 200)
            envelope = json.loads(body.decode("utf-8"))
            self.assertEqual(
                set(envelope.keys()), {"ok", "data", "error", "generated_at", "revision"}
            )
            revision = envelope["revision"]
            if kind == "projects":
                self.assertIsNone(revision)
                if revision_expected is not None:
                    self._assert_projects_envelope(envelope, revision_expected, states)
                else:
                    entry = next(
                        item
                        for item in envelope["data"]["projects"]
                        if item["project_id"] == pid
                    )
                    self._assert_projects_envelope(envelope, entry["revision"], states)
            else:
                self.assertIn(revision, {rev_a, rev_b})
                if revision_expected is not None:
                    self.assertEqual(revision, revision_expected)
                if kind == "activity":
                    self._assert_activity_envelope(envelope, revision, states)
                else:
                    self._assert_revision_envelope(envelope, revision, states, kind)
            return envelope

        # Explicit old-snapshot baseline.
        for path, kind in endpoints:
            status, _headers, body = http_get(port, path)
            validate_response(kind, status, body, rev_a)

        tmp_path = state_path.with_name(".state.json.atomic.tmp")

        def atomic_write(data: bytes) -> None:
            tmp_path.write_bytes(data)
            os.replace(tmp_path, state_path)

        start_barrier = threading.Barrier(6)
        mutator_done = threading.Event()
        mutator_errors: list[BaseException] = []
        worker_errors: list[BaseException] = []
        results: list[tuple[str, str, int, bytes]] = []
        results_lock = threading.Lock()

        def mutator() -> None:
            try:
                start_barrier.wait(timeout=5.0)
                end = time.monotonic() + 0.35
                while time.monotonic() < end:
                    atomic_write(states["bytes_b"])
                    time.sleep(0.008)
                    atomic_write(states["bytes_a"])
                    time.sleep(0.008)
                atomic_write(states["bytes_b"])
            except BaseException as exc:  # pragma: no cover - asserted below
                mutator_errors.append(exc)
            finally:
                mutator_done.set()

        def worker(index: int) -> None:
            local: list[tuple[str, str, int, bytes]] = []
            try:
                start_barrier.wait(timeout=5.0)
                cursor = index
                while not mutator_done.is_set():
                    path, kind = endpoints[cursor % len(endpoints)]
                    status, _headers, body = http_get(port, path)
                    local.append((path, kind, status, body))
                    cursor += 1
            except BaseException as exc:  # pragma: no cover - asserted below
                worker_errors.append(exc)
            finally:
                with results_lock:
                    results.extend(local)

        workers = [
            threading.Thread(target=worker, args=(index,), name=f"concurrency-reader-{index}")
            for index in range(4)
        ]
        mutator_thread = threading.Thread(target=mutator, name="concurrency-mutator")
        mutator_thread.start()
        for thread in workers:
            thread.start()
        start_barrier.wait(timeout=5.0)
        mutator_thread.join(timeout=8.0)
        for thread in workers:
            thread.join(timeout=10.0)
        self.assertFalse(mutator_thread.is_alive())
        self.assertTrue(all(not thread.is_alive() for thread in workers))
        self.assertEqual(mutator_errors, [])
        self.assertEqual(worker_errors, [])
        self.assertFalse(tmp_path.exists())
        self.assertGreaterEqual(len(results), 4)
        self.assertEqual({kind for _path, kind, _s, _b in results}, {kind for _p, kind in endpoints})

        for _path, kind, status, body in results:
            validate_response(kind, status, body)

        # Explicit new-snapshot baseline after the mutator finished on B.
        self.assertEqual(store.compute_revision(state_path.read_bytes()), rev_b)
        for path, kind in endpoints:
            status, _headers, body = http_get(port, path)
            validate_response(kind, status, body, rev_b)

        # Collect SSE state_changed events; every observed revision is A or B,
        # sequence increments by one with no consecutive duplicate revision,
        # and the final observed state reaches B.
        observed: list[tuple[dict[str, Any], dict[str, Any]]] = []
        deadline = time.monotonic() + 4.0
        saw_b = False
        while time.monotonic() < deadline:
            timeout = 0.4 if saw_b else max(0.05, deadline - time.monotonic())
            frame = stream.read_frame(timeout=timeout)
            if frame is None:
                if saw_b:
                    break
                continue
            self.assertNotEqual(frame.get("event"), "connected")
            self.assertEqual(frame.get("event"), "state_changed")
            data = frame["data"]
            self.assertEqual(data["project_id"], pid)
            self.assertEqual(data["epoch"], epoch)
            self.assertIn(data["revision"], {rev_a, rev_b})
            expected_state = (
                states["state_b"] if data["revision"] == rev_b else states["state_a"]
            )
            self.assertEqual(data["history_length"], len(expected_state["history"]))
            self.assertEqual(data["changed_domains"], sorted(data["changed_domains"]))
            self.assertTrue(set(data["changed_domains"]) <= set(sse.ALLOWED_DOMAIN_TAGS))
            self.assertNotIn("ses_fixture", frame["raw"])
            self.assertNotIn(".runtime-token", frame["raw"])
            observed.append((frame, data))
            if data["revision"] == rev_b:
                saw_b = True
        self.assertTrue(observed, "expected at least one SSE state_changed event")
        self.assertTrue(saw_b, "expected SSE to observe the final B snapshot")
        self.assertEqual(observed[-1][1]["revision"], rev_b)
        for index, (frame, data) in enumerate(observed, start=1):
            self.assertEqual(data["sequence"], index)
            self.assertEqual(frame.get("id"), f"{epoch}:{index}")
            if index > 1:
                self.assertNotEqual(data["revision"], observed[index - 2][1]["revision"])

        logs = handle.logs.getvalue()
        self.assertNotIn("Traceback", logs)
        self.assertNotIn("internal_error", logs)
        self.assertNotRegex(logs, r"\b500\b")

        stream.close()
        self.assert_cleanup(handle)
        handle.stop()
        self.assertEqual(guard.violations, [])


class WorkerAndShutdownTests(ConcurrencyBase):
    def test_worker_cap_saturation_releases_workers_and_connection_cap(self) -> None:
        handle = self.start_server(
            connection_cap=10,
            worker_cap=3,
            read_timeout=2.0,
            write_timeout=1.0,
        )
        server = handle.server
        port = server.port
        self.assertEqual(server.connection_cap, 3)
        sockets: list[socket.socket] = []
        try:
            for _ in range(3):
                sockets.append(socket.create_connection(("127.0.0.1", port), timeout=2.0))
            self.assertTrue(
                wait_until(lambda: server.active_connections == 3, timeout=3.0),
                f"active={server.active_connections}",
            )
            overload = raw_exchange(
                port,
                build_request("GET", "/api/health", f"127.0.0.1:{port}"),
                timeout=3.0,
            )
            head, sep, body = overload.partition(b"\r\n\r\n")
            self.assertTrue(sep)
            status, headers = parse_head(head)
            self.assertEqual(status, 503)
            self.assertEqual(
                headers.get("content-type"), http_module.HTTP_JSON_CONTENT_TYPE
            )
            self.assertEqual(headers.get("cache-control"), "no-store")
            self.assertIsNone(headers.get("etag"))
            for name, value in SECURITY_HEADERS.items():
                self.assertEqual(headers.get(name.lower()), value)
            envelope = json.loads(body.decode("utf-8"))
            self.assertIs(envelope["ok"], False)
            self.assertEqual(envelope["error"]["code"], "service_unavailable")
            self.assertEqual(
                envelope["error"]["details"], {"reason": "connection_cap", "cap": 3}
            )
            self.assertEqual(server.active_connections, 3)
        finally:
            for sock in sockets:
                sock.close()

        self.assertTrue(server.wait_for_idle(timeout=4.0))
        self.assertTrue(
            wait_until(lambda: not server.worker_threads(), timeout=4.0),
            "worker threads were not released",
        )
        self.assertTrue(
            wait_until(
                lambda: not [
                    thread
                    for thread in threading.enumerate()
                    if thread.is_alive()
                    and thread.name.startswith("dashboard-http-worker-")
                ],
                timeout=3.0,
            )
        )
        status, _headers, body = http_get(port, "/api/health")
        self.assertEqual(status, 200)
        self.assertIs(json.loads(body.decode("utf-8"))["ok"], True)

    def test_shutdown_releases_sse_pollers_workers_and_listening_socket(self) -> None:
        handle = self.start_server(broker_kwargs={"poll_interval": 0.1})
        server = handle.server
        port = server.port
        broker = server.broker
        pid = self.project_id
        stream = SseReader(port, pid)
        idle = socket.create_connection(("127.0.0.1", port), timeout=2.0)
        try:
            connected = stream.read_frame(timeout=2.0)
            self.assertIsNotNone(connected)
            assert connected is not None
            self.assertEqual(connected.get("event"), "connected")
            self.assertTrue(
                wait_until(lambda: server.active_connections >= 2, timeout=3.0),
                f"active={server.active_connections}",
            )
            self.assertTrue(
                wait_until(lambda: broker.poller_count() >= 1, timeout=2.0)
            )

            handle.stop()
            stream.close()
            idle.close()

            self.assertFalse(handle.thread.is_alive())
            self.assertTrue(getattr(server, "_closed", False))
            self.assertEqual(server.active_connections, 0)
            self.assertEqual(server.worker_threads(), [])
            self.assertTrue(broker.closed)
            self.assertEqual(broker.connection_count(pid), 0)
            self.assertEqual(broker.poller_count(), 0)
            self.assertTrue(
                wait_until(
                    lambda: not [
                        thread
                        for thread in threading.enumerate()
                        if thread.is_alive()
                        and (
                            thread.name.startswith("dashboard-http-worker-")
                            or thread.name.startswith("dashboard-sse-poller-")
                        )
                    ],
                    timeout=4.0,
                )
            )
            # server_close is idempotent and the listening socket is closed.
            server.server_close()
            with self.assertRaises((ConnectionRefusedError, OSError)):
                socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
        finally:
            stream.close()
            idle.close()
            handle.stop()


class SignalShutdownTests(ConcurrencyBase):
    def test_install_signal_handlers_sigint_sigterm_and_non_main_thread(self) -> None:
        originals = {
            sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)
        }
        try:
            for sig in (signal.SIGINT, signal.SIGTERM):
                with self.subTest(signal=sig):
                    stop = threading.Event()
                    restore = server_module.install_signal_handlers(stop)
                    self.assertIsNotNone(restore)
                    try:
                        os.kill(os.getpid(), sig)
                        self.assertTrue(
                            wait_until(stop.is_set, timeout=1.5),
                            "signal handler did not set stop_event",
                        )
                        self.assertTrue(stop.is_set())
                    finally:
                        assert restore is not None
                        restore()
                    self.assertEqual(signal.getsignal(sig), originals[sig])

            result: list[Any] = []
            thread = threading.Thread(
                target=lambda: result.append(
                    server_module.install_signal_handlers(threading.Event())
                )
            )
            thread.start()
            thread.join(timeout=3.0)
            self.assertFalse(thread.is_alive())
            self.assertEqual(result, [None])
            for sig, handler in originals.items():
                self.assertEqual(signal.getsignal(sig), handler)
        finally:
            for sig, handler in originals.items():
                signal.signal(sig, handler)

    def test_run_server_clean_shutdown_on_sigint_and_sigterm(self) -> None:
        config = DashboardConfig(
            data_root=self.root,
            static_root=self.static_root,
            port=0,
            host="127.0.0.1",
        )
        for sig in (signal.SIGTERM, signal.SIGINT):
            with self.subTest(signal=sig):
                original = signal.getsignal(sig)
                out = io.StringIO()
                captured: dict[str, Any] = {}

                def ready(url: str, server: Any) -> None:
                    captured["url"] = url
                    captured["server"] = server
                    captured["port"] = server.port
                    os.kill(os.getpid(), sig)

                code = server_module.run_server(
                    config,
                    ready_callback=ready,
                    install_signals=True,
                    out=out,
                )
                self.assertEqual(code, 0)
                self.assertIn("dashboard listening on", out.getvalue())
                self.assertIn("127.0.0.1:", captured.get("url", ""))
                self.assertEqual(signal.getsignal(sig), original)
                self.assertTrue(
                    wait_until(
                        lambda: not [
                            thread
                            for thread in threading.enumerate()
                            if thread.is_alive()
                            and thread.name == "dashboard-serve-loop"
                        ],
                        timeout=3.0,
                    )
                )
                self.assertTrue(getattr(captured["server"], "_closed", False))
                self.assertTrue(
                    wait_until(
                        lambda: not [
                            thread
                            for thread in threading.enumerate()
                            if thread.is_alive()
                            and (
                                thread.name.startswith("dashboard-http-worker-")
                                or thread.name.startswith("dashboard-sse-poller-")
                            )
                        ],
                        timeout=3.0,
                    )
                )
                with self.assertRaises((ConnectionRefusedError, OSError)):
                    socket.create_connection(
                        ("127.0.0.1", captured["port"]), timeout=0.5
                    ).close()


class RealRepositoryIsolationTests(ConcurrencyBase):
    def test_temp_state_changes_sse_and_reads_leave_real_repository_write_free(self) -> None:
        """Temp mutations/reads/SSE trigger zero in-process repository writes.

        The audit-hook write guard rejects and records any write-capable
        operation targeting the real repository root (including ``.autonomous``
        and new files) outside allowed temp roots.  A fixed non-secret allowlist
        snapshot additionally verifies the dashboard production source files
        are unchanged.  External process writes are not observed.
        """
        before_real = snapshot_stable_repository(REPO_ROOT)
        assert self.info.state_path is not None
        state_path = self.info.state_path
        original_bytes = state_path.read_bytes()
        original_revision = store.compute_revision(original_bytes)

        with RepositoryWriteGuard(allowed_roots=(self.root,)) as guard:
            handle = self.start_server(broker_kwargs={"poll_interval": 0.1})
            port = handle.server.port
            pid = self.project_id
            stream = SseReader(port, pid)
            try:
                connected = stream.read_frame(timeout=2.0)
                self.assertIsNotNone(connected)
                assert connected is not None
                self.assertEqual(connected["data"]["revision"], original_revision)
                for path in (
                    "/api/health",
                    "/api/projects",
                    f"/api/projects/{pid}/activity?limit=5",
                    f"/api/projects/{pid}/agents",
                ):
                    status, _headers, body = http_get(port, path)
                    self.assertEqual(status, 200)
                    self.assertIs(json.loads(body.decode("utf-8"))["ok"], True)

                changed_state = json.loads(original_bytes.decode("utf-8"))
                changed_state["updated_at"] = "2026-12-30T12:50:00+00:00"
                changed_bytes = fixtures.json_text(changed_state).encode("utf-8")
                tmp_path = state_path.with_name(".state.json.isolation.tmp")
                tmp_path.write_bytes(changed_bytes)
                os.replace(tmp_path, state_path)
                self.assertFalse(tmp_path.exists())
                self.assertNotEqual(
                    store.compute_revision(state_path.read_bytes()), original_revision
                )
                event = stream.read_frame(timeout=2.5)
                self.assertIsNotNone(event)
                assert event is not None
                self.assertEqual(event.get("event"), "state_changed")
                self.assertEqual(
                    event["data"]["revision"], store.compute_revision(changed_bytes)
                )
                status, _headers, body = http_get(
                    port, f"/api/projects/{pid}/documents"
                )
                self.assertEqual(status, 200)
            finally:
                stream.close()
                handle.stop()

        self.assertEqual(guard.violations, [])
        after_real = snapshot_stable_repository(REPO_ROOT)
        self.assertEqual(before_real, after_real)

    def test_write_guard_blocks_repository_writes_before_creating_or_modifying_files(
        self,
    ) -> None:
        token = f"{os.getpid()}-{time.time_ns()}"
        target = REPO_ROOT / f".write-guard-selftest-{token}.tmp"
        dir_target = REPO_ROOT / f".write-guard-selftest-dir-{token}"
        existing = REPO_ROOT / "dashboard" / "config.py"
        self.assertFalse(target.exists())
        self.assertFalse(dir_target.exists())
        before_existing = existing.read_bytes()
        before_snapshot = snapshot_stable_repository(REPO_ROOT)
        self.addCleanup(lambda: target.unlink(missing_ok=True))
        self.addCleanup(
            lambda: (
                dir_target.rmdir()
                if dir_target.is_dir() and not dir_target.is_symlink()
                else None
            )
        )
        source = self.root / f"write-guard-source-{token}.tmp"
        source.write_text("source", encoding="utf-8")
        with RepositoryWriteGuard(allowed_roots=(self.root,)) as guard:
            # Pure lexical detection covers secret/mutable repository trees
            # without reading or stat'ing the real paths.
            for hidden in (
                REPO_ROOT / ".autonomous" / f"selftest-{token}.tmp",
                REPO_ROOT / ".opencode" / "plugins" / f"selftest-{token}",
            ):
                with self.assertRaises(RepositoryWriteBlocked):
                    guard.check_path("open", hidden)
            with self.assertRaises(RepositoryWriteBlocked):
                target.write_text("blocked", encoding="utf-8")
            self.assertFalse(target.exists())
            with self.assertRaises(RepositoryWriteBlocked):
                target.write_bytes(b"blocked")
            self.assertFalse(target.exists())
            with self.assertRaises(RepositoryWriteBlocked):
                with open(target, "x", encoding="utf-8"):
                    pass
            self.assertFalse(target.exists())
            with self.assertRaises(RepositoryWriteBlocked):
                with open(existing, "a", encoding="utf-8"):
                    pass
            self.assertEqual(existing.read_bytes(), before_existing)
            with self.assertRaises(RepositoryWriteBlocked):
                fd = os.open(target, os.O_CREAT | os.O_WRONLY, 0o600)
                os.close(fd)
            self.assertFalse(target.exists())
            with self.assertRaises(RepositoryWriteBlocked):
                os.mkdir(dir_target)
            self.assertFalse(dir_target.exists())
            with self.assertRaises(RepositoryWriteBlocked):
                os.replace(source, target)
            self.assertFalse(target.exists())
            self.assertTrue(source.is_file())
            with self.assertRaises(RepositoryWriteBlocked):
                os.unlink(target)
            with self.assertRaises(RepositoryWriteBlocked):
                os.rmdir(dir_target)
            with self.assertRaises(RepositoryWriteBlocked):
                os.chmod(target, 0o600)
            with self.assertRaises(RepositoryWriteBlocked):
                os.truncate(target, 0)
            with self.assertRaises(RepositoryWriteBlocked):
                os.symlink(source, target)
            self.assertFalse(target.exists() or target.is_symlink())
        self.assertEqual(existing.read_bytes(), before_existing)
        self.assertEqual(snapshot_stable_repository(REPO_ROOT), before_snapshot)
        self.assertFalse(target.exists())
        self.assertFalse(dir_target.exists())
        violation_paths = [path for _op, path in guard.violations]
        self.assertGreaterEqual(len(violation_paths), 12)
        self.assertIn(str(target), violation_paths)
        self.assertIn(
            str(REPO_ROOT / ".autonomous" / f"selftest-{token}.tmp"),
            violation_paths,
        )

    def test_fingerprint_tree_refuses_repository_root_and_allows_temp_root(self) -> None:
        for refused in (REPO_ROOT, REPO_ROOT / "dashboard"):
            with self.assertRaises(AssertionError):
                fingerprint_tree(refused)
        snapshot = fingerprint_tree(self.root)
        self.assertEqual(snapshot, fingerprint_tree(self.root))

    def test_stable_snapshot_never_reads_secret_or_mutable_roots(self) -> None:
        observed: set[str] = set()
        original_read_bytes = Path.read_bytes
        original_read_text = Path.read_text
        original_path_open = Path.open
        original_open = builtins.open
        original_io_open = io.open
        original_lstat = os.lstat
        original_stat = os.stat
        original_os_open = os.open
        original_scandir = os.scandir

        def record(value: Any) -> None:
            if isinstance(value, int):
                observed.add(f"<fd:{value}>")
                return
            try:
                candidate = Path(os.fspath(value))
                if not candidate.is_absolute():
                    candidate = REPO_ROOT / candidate
                observed.add(candidate.relative_to(REPO_ROOT).as_posix())
            except (TypeError, ValueError):
                observed.add(str(value))

        def spy_read_bytes(path_self: Path) -> bytes:
            record(path_self)
            return original_read_bytes(path_self)

        def spy_read_text(path_self: Path, *args: Any, **kwargs: Any) -> str:
            record(path_self)
            return original_read_text(path_self, *args, **kwargs)

        def spy_path_open(path_self: Path, *args: Any, **kwargs: Any) -> Any:
            record(path_self)
            return original_path_open(path_self, *args, **kwargs)

        def spy_builtin_open(file: Any, *args: Any, **kwargs: Any) -> Any:
            record(file)
            return original_open(file, *args, **kwargs)

        def spy_io_open(file: Any, *args: Any, **kwargs: Any) -> Any:
            record(file)
            return original_io_open(file, *args, **kwargs)

        def spy_lstat(path: Any, *args: Any, **kwargs: Any) -> Any:
            record(path)
            return original_lstat(path, *args, **kwargs)

        def spy_stat(path: Any, *args: Any, **kwargs: Any) -> Any:
            record(path)
            return original_stat(path, *args, **kwargs)

        def spy_os_open(path: Any, *args: Any, **kwargs: Any) -> int:
            record(path)
            return original_os_open(path, *args, **kwargs)

        def spy_scandir(path: Any = ".") -> Any:
            record(path)
            return original_scandir(path)

        with mock.patch.object(Path, "read_bytes", spy_read_bytes), mock.patch.object(
            Path, "read_text", spy_read_text
        ), mock.patch.object(Path, "open", spy_path_open), mock.patch(
            "builtins.open", spy_builtin_open
        ), mock.patch.object(io, "open", spy_io_open), mock.patch.object(
            os, "lstat", spy_lstat
        ), mock.patch.object(os, "stat", spy_stat), mock.patch.object(
            os, "open", spy_os_open
        ), mock.patch.object(os, "scandir", spy_scandir):
            snapshot = snapshot_stable_repository(REPO_ROOT)
        self.assertTrue(snapshot)
        self.assertTrue(observed, "snapshot should hash fixed production files")
        allowed = set(STABLE_REPOSITORY_PATHS)
        for rel in observed:
            parts = PurePosixPath(rel).parts
            self.assertEqual(parts[0], "dashboard", rel)
            for part in parts:
                self.assertNotIn(part, FORBIDDEN_SNAPSHOT_PARTS, rel)
                self.assertFalse(part.startswith(FORBIDDEN_SNAPSHOT_PREFIXES), rel)
                self.assertNotIn(part, (".opencode", ".autonomous"), rel)
            self.assertIn(rel, allowed, f"snapshot touched non-allowlisted path: {rel}")

    def test_stable_snapshot_allowlist_rejects_forbidden_paths_before_reads(self) -> None:
        for rel in (
            ".opencode/plugins/model-lock.ts",
            ".autonomous/projects/p/state.json",
            "dashboard/.env",
            "dashboard/.runtime-token",
            "dashboard/../.opencode/x",
            "/etc/passwd",
        ):
            with self.assertRaises(AssertionError):
                _validated_snapshot_rel(rel)
        with mock.patch.object(
            sys.modules[__name__],
            "STABLE_REPOSITORY_PATHS",
            (".opencode/plugins/model-lock.ts",) + STABLE_REPOSITORY_PATHS,
        ), mock.patch.object(
            Path, "read_bytes", side_effect=AssertionError("forbidden snapshot read")
        ), mock.patch.object(
            os, "lstat", side_effect=AssertionError("forbidden snapshot stat")
        ):
            with self.assertRaises(AssertionError):
                snapshot_stable_repository(REPO_ROOT)


if __name__ == "__main__":
    unittest.main()
