"""Tests for the hardened dashboard HTTP server, routes, static serving and CLI (T-013).

Coverage:
* Single phase-tagged ``ROUTE_SPECS`` registry with phase-filtered expected
  allowlists, malformed/duplicate/extra rejection, exact ModuleNotFoundError
  skip semantics for the optional phase3 module and fail-visible broken
  phase3 import/registration.
* Full Phase 2 JSON route contract over a real loopback server with an
  injected temp ``data_root``/``static_root`` (in-process write guard prevents
  real-repository writes and records zero violations; the snapshot helpers
  never read/stat real ``.autonomous`` state, ``.runtime-token`` or other
  secret paths):
  envelopes, revisions, ETag/304, HEAD empty body, renderer errors, 400/404/405
  status mappings, no Set-Cookie/Authorization/CORS headers.
* Host/Origin validation (absent/empty/duplicate/foreign/wrong-port/IPv6 and
  cross-origin), security/CSP/no-store headers, request line/header/body/path/
  query bounds, unsupported content-type handling and malformed requests.
* Static serving from injected temp static root: MIME types incl ``.mjs``,
  symlink/traversal/encoded/backslash/dotfile/secret rejection, no directory
  listing, ETag/304 freshness and cache-control isolation from API responses.
* SSE HTTP integration: subscribe-before-headers, connected frame, required
  headers, HEAD no-subscription, 503 cap refusal, write-timeout marking and
  unsubscribe/poller cleanup.
* Worker/connection semaphore cap 64 with structured 503, slow/idle client
  timeouts without thread leaks, sanitized error envelopes/logs with canary
  tokens/sessions/absolute paths, and CLI non-loopback/busy-port/graceful
  shutdown helpers.
"""
from __future__ import annotations

import atexit
import builtins
import hashlib
import http.client
import importlib.util
import io
import json
import os
import socket
import stat
import sys
import tempfile
import threading
import time
import types
import unittest
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any
from unittest import mock

# Restricted test shells may reject `PYTHONDONTWRITEBYTECODE=1 python3 -B`;
# stop this process from writing bytecode for the remaining dashboard imports.
sys.dont_write_bytecode = True

from dashboard import (
    config as config_module,
    documents,
    errors,
    http as http_module,
    logging as dashboard_logging,
    paths,
    projects_api,
    routes,
    server as server_module,
    sse,
    store,
)
from dashboard.config import (
    ACTIVITY_QUERY_PARAMS,
    ALLOWED_HTTP_METHODS,
    API_VERSION,
    CONTENT_SECURITY_POLICY,
    DASHBOARD_VERSION,
    PHASE2_ROUTE_PATTERNS,
    PHASE3_ROUTE_PATTERNS,
    SECURITY_HEADERS,
    DashboardConfig,
)
from dashboard.errors import DashboardError
from dashboard.tests import fixtures

FIXED_NOW = datetime(2026, 12, 30, 12, 5, 0, tzinfo=timezone.utc)
FIXED_NOW_ISO = "2026-12-30T12:05:00+00:00"
REPO_ROOT = Path(__file__).resolve().parents[2]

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


def _process_start_ns() -> int:
    """Best-effort wall-clock process start time (Linux procfs, safe fallback)."""
    try:
        proc_stat = Path("/proc/self/stat").read_text(encoding="ascii")
        fields_after_comm = proc_stat.rsplit(")", 1)[1].split()
        start_ticks = int(fields_after_comm[19])  # field 22: starttime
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
    """Remove only bytecode caches for dashboard modules loaded by this process.

    The permitted restricted-shell fallback runs plain ``python3 -m unittest``
    (env-prefixed ``-B`` invocations are rejected), so this process may write
    bytecode.  This hook never walks the repository or recursively deletes
    directories: it derives the exact ``__pycache__/*.pyc`` path for each
    already-loaded module under ``dashboard/`` whose cache file was created at
    or after process start, unlinks only that regular file (never a symlink)
    and removes the parent ``__pycache__`` directory only when ``os.rmdir``
    confirms it is empty.  Pre-existing unrelated/stale cache files are left
    untouched.
    """
    cache_dirs: set[Path] = set()
    dashboard_root = _DASHBOARD_PACKAGE_DIR
    for module in list(sys.modules.values()):
        module_file = getattr(module, "__file__", None)
        if not isinstance(module_file, str) or not module_file:
            continue
        source = Path(module_file)
        try:
            resolved = source.resolve()
        except OSError:
            continue
        if not resolved.is_relative_to(dashboard_root):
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


# --------------------------------------------------------------------------- generic helpers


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


class Response:
    def __init__(self, status: int, headers: dict[str, str], body: bytes) -> None:
        self.status = status
        self.headers = headers
        self.body = body

    def header(self, name: str) -> str | None:
        return self.headers.get(name.lower())

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8"))

    def text(self) -> str:
        return self.body.decode("utf-8", "replace")


def parse_head_bytes(head: bytes) -> tuple[int, dict[str, str]]:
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


def parse_raw_response(raw: bytes) -> Response:
    head, sep, body = raw.partition(b"\r\n\r\n")
    if not sep:
        raise AssertionError(f"incomplete HTTP response: {raw[:200]!r}")
    status, headers = parse_head_bytes(head)
    return Response(status, headers, body)


def raw_payload(
    method: str,
    target: str,
    *,
    host: str | None = None,
    origin: str | None = None,
    headers: dict[str, str] | list[tuple[str, str]] | None = None,
    body: bytes = b"",
    version: str = "HTTP/1.1",
    add_content_length: bool = False,
) -> bytes:
    lines = [f"{method} {target} {version}"]
    if host is not None:
        lines.append(f"Host: {host}")
    if origin is not None:
        lines.append(f"Origin: {origin}")
    items = headers.items() if isinstance(headers, dict) else (headers or [])
    for name, value in items:
        lines.append(f"{name}: {value}")
    if add_content_length and body:
        lines.append(f"Content-Length: {len(body)}")
    return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + body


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


def open_sse_socket(
    port: int,
    payload: bytes,
    *,
    timeout: float = 4.0,
    read_frame: bool = True,
) -> tuple[socket.socket, int, dict[str, str], bytes]:
    sock = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    sock.sendall(payload)
    sock.settimeout(timeout)
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            break
        buf += chunk
    head, _sep, rest = buf.partition(b"\r\n\r\n")
    status, headers = parse_head_bytes(head)
    if read_frame and status == 200:
        while b"\n\n" not in rest:
            chunk = sock.recv(4096)
            if not chunk:
                break
            rest += chunk
    return sock, status, headers, rest


def parse_sse_frame(frame: bytes) -> dict[str, Any]:
    assert frame.endswith(b"\n\n"), repr(frame)
    assert b"\r" not in frame, repr(frame)
    parsed: dict[str, Any] = {"data": None, "comments": []}
    data_lines: list[str] = []
    for line in frame[:-2].decode("utf-8").split("\n"):
        if line.startswith(":"):
            parsed["comments"].append(line)
            continue
        name, _sep, value = line.partition(":")
        if value.startswith(" "):
            value = value[1:]
        if name == "data":
            data_lines.append(value)
        else:
            parsed[name] = value
    if data_lines:
        parsed["data"] = json.loads("\n".join(data_lines))
    return parsed


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- registry tests


class RouteRegistryTests(unittest.TestCase):
    def test_route_specs_phase2_allowlist_and_phase_filtered_views(self) -> None:
        self.assertEqual(len(routes.ROUTE_SPECS), len(PHASE2_ROUTE_PATTERNS))
        self.assertEqual(tuple(spec.pattern for spec in routes.ROUTE_SPECS), tuple(PHASE2_ROUTE_PATTERNS))
        for spec in routes.ROUTE_SPECS:
            self.assertEqual(spec.phase, "phase2")
            self.assertEqual(spec.methods, tuple(ALLOWED_HTTP_METHODS))
            self.assertTrue(callable(spec.handler))
            if spec.pattern == "/api/projects/{projectId}/activity":
                self.assertEqual(spec.query_params, tuple(ACTIVITY_QUERY_PARAMS))
            else:
                self.assertEqual(spec.query_params, ())

        missing = ModuleNotFoundError(
            "No module named 'dashboard.routes_phase3'",
            name="dashboard.routes_phase3",
        )
        # Genuine absence requires patching every lookup point used by
        # routes.py: no sys.modules entry, find_spec -> None, and import
        # raising the exact phase3 module name.  A real routes_phase3.py in
        # the workspace must not turn this absence simulation into a
        # present-but-broken fail-visible case.
        had_phase3_entry = routes.PHASE3_MODULE in sys.modules
        with mock.patch.dict(sys.modules):
            sys.modules.pop(routes.PHASE3_MODULE, None)
            self.assertNotIn(routes.PHASE3_MODULE, sys.modules)
            with mock.patch.object(
                routes.importlib.util, "find_spec", return_value=None
            ) as find_spec_mock, mock.patch.object(
                routes.importlib, "import_module", side_effect=missing
            ) as import_module_mock:
                registry = routes.build_registry()
            find_spec_mock.assert_called_once_with(routes.PHASE3_MODULE)
            import_module_mock.assert_called_once_with(routes.PHASE3_MODULE)
            self.assertNotIn(routes.PHASE3_MODULE, sys.modules)
        self.assertEqual(routes.PHASE3_MODULE in sys.modules, had_phase3_entry)
        self.assertEqual(tuple(registry.loaded_phases), ("phase2",))
        self.assertEqual(list(registry.phases), ["phase2"])
        self.assertEqual(
            tuple(spec.pattern for spec in registry.specs), tuple(PHASE2_ROUTE_PATTERNS)
        )
        self.assertEqual(
            tuple(spec.pattern for spec in registry.routes), tuple(PHASE2_ROUTE_PATTERNS)
        )
        self.assertEqual(
            tuple(spec.pattern for spec in registry.phase_specs("phase2")),
            tuple(PHASE2_ROUTE_PATTERNS),
        )
        self.assertEqual(registry.phase_specs("phase3"), ())
        self.assertEqual(
            registry.expected_allowlists["phase2"], tuple(PHASE2_ROUTE_PATTERNS)
        )
        self.assertEqual(
            registry.expected_allowlists()["phase2"], tuple(PHASE2_ROUTE_PATTERNS)
        )
        self.assertEqual(
            registry.expected_patterns("phase2"), tuple(PHASE2_ROUTE_PATTERNS)
        )
        self.assertEqual(registry.expected_patterns("phase3"), ())
        self.assertEqual(
            routes.expected_allowlists(registry, "phase2"), tuple(PHASE2_ROUTE_PATTERNS)
        )

        spec, params = registry.match("/api/projects/p/documents/REVIEWS/index.md")
        self.assertIsNotNone(spec)
        assert spec is not None
        self.assertEqual(spec.pattern, "/api/projects/{projectId}/documents/{docId}")
        self.assertEqual(params, {"projectId": "p", "docId": "REVIEWS/index.md"})
        spec, params = registry.match("/static/js/app.mjs")
        assert spec is not None
        self.assertEqual(spec.pattern, "/static/{assetPath}")
        self.assertEqual(params, {"assetPath": "js/app.mjs"})
        spec, _params = registry.match("/")
        assert spec is not None
        self.assertEqual(spec.pattern, "/")
        self.assertEqual(registry.match("/unknown/path"), (None, {}))

    def test_phase3_good_registration_and_fail_visible_broken_modules(self) -> None:
        def good_register(registry: routes.RouteRegistry) -> None:
            for pattern in PHASE3_ROUTE_PATTERNS:
                registry.register(
                    routes.RouteSpec(
                        phase="phase3",
                        pattern=pattern,
                        methods=("GET", "HEAD"),
                        handler=lambda ctx, _p=pattern: {
                            "ok": True,
                            "data": {"pattern": _p},
                            "error": None,
                            "generated_at": "2026-12-30T12:05:00+00:00",
                            "revision": None,
                        },
                    )
                )

        good_module = types.ModuleType("dashboard.routes_phase3")
        good_module.register_phase3_routes = good_register
        with mock.patch.dict(sys.modules, {"dashboard.routes_phase3": good_module}):
            registry = routes.build_registry()
        self.assertEqual(tuple(registry.loaded_phases), ("phase2", "phase3"))
        self.assertEqual(len(registry.specs), len(PHASE2_ROUTE_PATTERNS) + len(PHASE3_ROUTE_PATTERNS))
        self.assertEqual(
            tuple(spec.pattern for spec in registry.phase_specs("phase3")),
            tuple(PHASE3_ROUTE_PATTERNS),
        )
        self.assertEqual(
            registry.expected_allowlists["phase3"], tuple(PHASE3_ROUTE_PATTERNS)
        )
        spec, params = registry.match("/api/projects/demo/reviews")
        assert spec is not None
        self.assertEqual(spec.phase, "phase3")
        self.assertEqual(params, {"projectId": "demo"})
        spec, params = registry.match("/api/projects/demo/tasks/T-001")
        assert spec is not None
        self.assertEqual(params, {"projectId": "demo", "taskId": "T-001"})

        class BrokenModule(types.ModuleType):
            pass

        def build_module(*, register: Any = None, attr: bool = True) -> types.ModuleType:
            module = types.ModuleType("dashboard.routes_phase3")
            if attr:
                module.register_phase3_routes = register
            return module

        def register_partial(registry: routes.RouteRegistry) -> None:
            registry.register(
                routes.RouteSpec(
                    phase="phase3",
                    pattern="/api/projects/{projectId}/workflow",
                    handler=lambda ctx: {},
                )
            )

        def register_extra(registry: routes.RouteRegistry) -> None:
            registry.register(
                routes.RouteSpec(
                    phase="phase3",
                    pattern="/api/projects/{projectId}/extra",
                    handler=lambda ctx: {},
                )
            )

        def register_duplicate(registry: routes.RouteRegistry) -> None:
            registry.register(
                routes.RouteSpec(
                    phase="phase2",
                    pattern="/api/health",
                    handler=lambda ctx: {},
                )
            )

        def register_bad_method(registry: routes.RouteRegistry) -> None:
            registry.register(
                routes.RouteSpec(
                    phase="phase3",
                    pattern="/api/projects/{projectId}/workflow",
                    methods=("POST",),
                    handler=lambda ctx: {},
                )
            )

        broken_modules: list[tuple[str, Any]] = [
            ("missing_attr", build_module(register=None, attr=False)),
            ("missing_callable", build_module(register="nope", attr=True)),
            (
                "raises",
                build_module(
                    register=lambda registry: (_ for _ in ()).throw(RuntimeError("boom")),
                ),
            ),
            ("incomplete", build_module(register=register_partial)),
            ("extra_pattern", build_module(register=register_extra)),
            ("duplicate", build_module(register=register_duplicate)),
            ("bad_method", build_module(register=register_bad_method)),
        ]
        for label, module in broken_modules:
            with self.subTest(case=label):
                with mock.patch.dict(sys.modules, {"dashboard.routes_phase3": module}):
                    with self.assertRaises(routes.RouteRegistryError):
                        routes.build_registry()

        with self.subTest(case="import_error"):
            with mock.patch.object(
                routes.importlib,
                "import_module",
                side_effect=ImportError("present but broken"),
            ):
                with self.assertRaises(routes.RouteRegistryError):
                    routes.build_registry()
        with self.subTest(case="missing_dependency_not_swallowed"):
            dep_error = ModuleNotFoundError("No module named 'missing_dep'", name="missing_dep")
            with mock.patch.object(
                routes.importlib, "import_module", side_effect=dep_error
            ):
                with self.assertRaises(routes.RouteRegistryError):
                    routes.build_registry()

        with self.subTest(case="present_module_exact_self_module_not_found"):
            # A present module (in sys.modules) that raises ModuleNotFoundError
            # with the phase3 module name must NOT be treated as absent.
            present_module = build_module(register=lambda registry: None)
            exact_self_error = ModuleNotFoundError(
                "No module named 'dashboard.routes_phase3'",
                name="dashboard.routes_phase3",
            )
            with mock.patch.dict(
                sys.modules, {"dashboard.routes_phase3": present_module}
            ):
                with mock.patch.object(
                    routes.importlib, "import_module", side_effect=exact_self_error
                ):
                    with self.assertRaises(routes.RouteRegistryError) as caught:
                        routes.build_registry()
            self.assertIn("phase3 route module failed to import", caught.exception.message)

        with self.subTest(case="present_spec_exact_self_module_not_found"):
            # A discoverable module spec (file present) is also present even
            # when the import attempt raises the exact phase3 module name.
            exact_spec_error = ModuleNotFoundError(
                "No module named 'dashboard.routes_phase3'",
                name="dashboard.routes_phase3",
            )
            with mock.patch.object(
                routes.importlib.util, "find_spec", return_value=object()
            ):
                with mock.patch.object(
                    routes.importlib, "import_module", side_effect=exact_spec_error
                ):
                    with self.assertRaises(routes.RouteRegistryError) as caught:
                        routes.build_registry()
            self.assertIn("phase3 route module failed to import", caught.exception.message)

        with self.subTest(case="present_module_missing_submodule"):
            present_module = build_module(register=lambda registry: None)
            submodule_error = ModuleNotFoundError(
                "No module named 'dashboard.routes_phase3.missing_sub'",
                name="dashboard.routes_phase3.missing_sub",
            )
            with mock.patch.dict(
                sys.modules, {"dashboard.routes_phase3": present_module}
            ):
                with mock.patch.object(
                    routes.importlib, "import_module", side_effect=submodule_error
                ):
                    with self.assertRaises(routes.RouteRegistryError) as caught:
                        routes.build_registry()
            self.assertIn("phase3 route module failed to import", caught.exception.message)

    def test_canonical_json_and_error_envelope_scrubbing(self) -> None:
        value = {"b": 1, "a": [2]}
        self.assertEqual(
            http_module.canonical_json_bytes(value),
            b'{"a":[2],"b":1}',
        )
        canary = "plain-canary-session-XYZ789"
        token = "b" * 64
        path = "/home/secret/example/.autonomous/projects/p/state.json"
        env = http_module.build_error_envelope(
            "degraded",
            f"bad {canary} {token} {path} .opencode/plugins/.runtime-token",
            status=503,
            details={"field": "limit", "note": canary},
            revision="sha256:" + "d" * 64,
            data_root=Path("/home/secret/example"),
            clock=lambda: FIXED_NOW,
        )
        self.assertEqual(
            set(env.keys()), {"ok", "data", "error", "generated_at", "revision"}
        )
        self.assertFalse(env["ok"])
        self.assertIsNone(env["data"])
        self.assertEqual(env["generated_at"], FIXED_NOW_ISO)
        self.assertEqual(env["revision"], "sha256:" + "d" * 64)
        text = json.dumps(env)
        for forbidden in (canary, token, path, ".runtime-token", "Traceback"):
            self.assertNotIn(forbidden, text)
        self.assertIn("field", env["error"]["details"])


def build_mixed_project_count_root(root: Path) -> Path:
    """Create healthy + degraded/corrupt/missing/symlink entries in a temp root."""
    fixtures.build_healthy_root(
        root,
        "healthy-project",
        task_count=3,
        wave_count=1,
        event_count=5,
    )
    projects = root / ".autonomous" / "projects"
    outside = root / "outside"
    outside.mkdir()
    (outside / "state.json").write_text("{not valid json", encoding="utf-8")

    # Degraded: symlinked state file (load fails symlink_rejected, still counted).
    degraded = projects / "degraded-project"
    degraded.mkdir(parents=True)
    (degraded / "state.json").symlink_to(outside / "state.json")

    # Corrupt: invalid JSON state (counted as degraded).
    corrupt = projects / "corrupt-project"
    corrupt.mkdir(parents=True)
    (corrupt / "state.json").write_text("{broken", encoding="utf-8")

    # Missing: directory without state.json (counted as degraded).
    (projects / "missing-project").mkdir(parents=True)

    # Skipped entries: symlinked project dir, invalid id and non-directory file.
    (projects / "symlink-project").symlink_to(outside, target_is_directory=True)
    (projects / "-bad").mkdir()
    (projects / "README.md").write_text("not a project\n", encoding="utf-8")
    return root


MIXED_PROJECT_IDS = [
    "corrupt-project",
    "degraded-project",
    "healthy-project",
    "missing-project",
]


class StoreProjectCountTests(unittest.TestCase):
    def _mixed_root(self) -> Path:
        tmp = tempfile.TemporaryDirectory(prefix="dash-project-count-")
        self.addCleanup(tmp.cleanup)
        return build_mixed_project_count_root(Path(tmp.name))

    def _config(self, root: Path) -> DashboardConfig:
        return DashboardConfig(
            data_root=root,
            static_root=root / "dashboard" / "static",
            clock=lambda: FIXED_NOW,
            port=0,
        )

    def test_project_ids_and_count_match_list_projects_without_reads(self) -> None:
        root = self._mixed_root()
        config = self._config(root)
        entries = store.list_projects(config)
        self.assertEqual([entry.project_id for entry in entries], MIXED_PROJECT_IDS)
        by_id = {entry.project_id: entry for entry in entries}
        self.assertFalse(by_id["healthy-project"].degraded)
        self.assertTrue(by_id["degraded-project"].degraded)
        self.assertEqual(by_id["degraded-project"].error_code, "symlink_rejected")
        self.assertTrue(by_id["corrupt-project"].degraded)
        self.assertEqual(by_id["corrupt-project"].error_code, "corrupt_state")
        self.assertTrue(by_id["missing-project"].degraded)
        self.assertEqual(by_id["missing-project"].error_code, "project_not_found")
        self.assertNotIn("symlink-project", by_id)

        with mock.patch.object(
            store,
            "safe_read_bytes",
            side_effect=AssertionError("state/config content must not be read"),
        ), mock.patch.object(
            store,
            "load_snapshot",
            side_effect=AssertionError("snapshot must not be loaded"),
        ), mock.patch.object(
            store,
            "build_index",
            side_effect=AssertionError("SnapshotIndex must not be built"),
        ):
            self.assertEqual(store.list_project_ids(config), MIXED_PROJECT_IDS)
            self.assertEqual(store.list_project_ids(root), MIXED_PROJECT_IDS)
            self.assertEqual(store.count_projects(config), len(MIXED_PROJECT_IDS))
            self.assertEqual(store.count_projects(str(root)), len(MIXED_PROJECT_IDS))

    def test_project_count_missing_and_unsafe_projects_root(self) -> None:
        with tempfile.TemporaryDirectory(prefix="dash-project-count-empty-") as tmp:
            root = Path(tmp)
            config = self._config(root)
            self.assertEqual(store.list_project_ids(config), [])
            self.assertEqual(store.count_projects(config), 0)

            (root / ".autonomous").mkdir()
            outside = root / "outside-projects"
            outside.mkdir()
            (root / ".autonomous" / "projects").symlink_to(
                outside, target_is_directory=True
            )
            for call in (store.list_project_ids, store.count_projects):
                with self.subTest(call=call.__name__):
                    with self.assertRaises(store.StoreError) as caught:
                        call(config)
                    self.assertEqual(caught.exception.code, "unsafe_root")


# --------------------------------------------------------------------------- server test base


class ServerTestBase(unittest.TestCase):
    _tmp: tempfile.TemporaryDirectory[str]
    root: Path
    static_root: Path
    info: fixtures.FixtureInfo
    project_id: str

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls._tmp = tempfile.TemporaryDirectory(prefix="dash-http-data-")
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.root = Path(cls._tmp.name)
        cls.info = fixtures.build_healthy_root(cls.root)
        cls.project_id = cls.info.project_id
        cls.static_root = cls.root / "dashboard" / "static"
        (cls.static_root / "assets").mkdir(parents=True, exist_ok=True)
        (cls.static_root / "index.html").write_text(
            "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            "<title>Dashboard</title></head><body><main><h1>Dashboard</h1></main></body></html>\n",
            encoding="utf-8",
        )
        (cls.static_root / "assets" / "app.css").write_text("body{margin:0}\n", encoding="utf-8")
        (cls.static_root / "assets" / "module.mjs").write_text(
            "export const answer = 42;\n", encoding="utf-8"
        )

    # -- fixtures / lifecycle ---------------------------------------------
    def make_temp_dir(self, prefix: str = "dash-http-tmp-") -> Path:
        td = tempfile.TemporaryDirectory(prefix=prefix)
        self.addCleanup(td.cleanup)
        return Path(td.name)

    def make_static_root(self, files: dict[str, str | bytes] | None = None) -> Path:
        root = self.make_temp_dir("dash-http-static-")
        default = {
            "index.html": "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            "<title>Test</title></head><body><main><h1>Test</h1></main></body></html>\n",
            "assets/app.css": "body{margin:0}\n",
            "assets/module.mjs": "export const value = 7;\n",
        }
        merged = dict(default)
        if files:
            merged.update(files)
        for rel, content in merged.items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, bytes):
                path.write_bytes(content)
            else:
                path.write_text(content, encoding="utf-8")
        return root

    def start_server(
        self,
        *,
        data_root: Path | None = None,
        static_root: Path | None = None,
        clock: Any = None,
        port: int = 0,
        host: str = "127.0.0.1",
        **kwargs: Any,
    ) -> http_module.DashboardHTTPServer:
        config = DashboardConfig(
            data_root=data_root if data_root is not None else self.root,
            static_root=static_root if static_root is not None else self.static_root,
            clock=clock or (lambda: FIXED_NOW),
            port=port,
            host=host,
        )
        kwargs.setdefault("read_timeout", 2.0)
        kwargs.setdefault("write_timeout", 2.0)
        kwargs.setdefault("log_stream", io.StringIO())
        server = http_module.create_server(config, **kwargs)
        thread = threading.Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.02},
            name=f"test-dashboard-serve-{id(server)}",
            daemon=True,
        )
        thread.start()
        self.addCleanup(self._stop_server, server, thread)
        return server

    @staticmethod
    def _stop_server(server: http_module.DashboardHTTPServer, thread: threading.Thread) -> None:
        try:
            server.shutdown()
        except Exception:
            pass
        try:
            thread.join(timeout=4.0)
        except Exception:
            pass
        try:
            server.server_close()
        except Exception:
            pass

    def request(
        self,
        server: http_module.DashboardHTTPServer,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        body: bytes | None = None,
        timeout: float = 10.0,
    ) -> Response:
        conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=timeout)
        try:
            conn.request(method, path, body=body, headers=dict(headers or {}))
            resp = conn.getresponse()
            data = resp.read()
            header_map: dict[str, str] = {}
            for name, value in resp.getheaders():
                key = name.lower()
                if key in header_map:
                    header_map[key] = header_map[key] + ", " + value
                else:
                    header_map[key] = value
            return Response(resp.status, header_map, data)
        finally:
            conn.close()

    # -- assertions -------------------------------------------------------
    def assert_security_headers(self, response: Response) -> None:
        for name, value in SECURITY_HEADERS.items():
            self.assertEqual(
                response.header(name),
                value,
                msg=f"missing/wrong security header {name} for status {response.status}",
            )
        self.assertEqual(response.header("content-security-policy"), CONTENT_SECURITY_POLICY)
        for forbidden in (
            "set-cookie",
            "authorization",
            "www-authenticate",
            "location",
            "vary",
        ):
            self.assertIsNone(response.header(forbidden), msg=f"forbidden header {forbidden}")
        cors_headers = [
            name for name in response.headers if name.startswith("access-control-")
        ]
        self.assertEqual(cors_headers, [], msg="CORS headers must never be emitted")

    def assert_envelope(
        self,
        response: Response,
        *,
        ok: bool,
        revision: Any = ...,
    ) -> dict[str, Any]:
        self.assertEqual(
            response.header("content-type"), http_module.HTTP_JSON_CONTENT_TYPE
        )
        data = response.json()
        self.assertEqual(
            set(data.keys()), {"ok", "data", "error", "generated_at", "revision"}
        )
        self.assertIs(data["ok"], ok)
        self.assertEqual(data["generated_at"], FIXED_NOW_ISO)
        if ok:
            self.assertIsNone(data["error"])
        else:
            self.assertIsNone(data["data"])
            self.assertIsInstance(data["error"], dict)
            self.assertIsInstance(data["error"].get("code"), str)
            self.assertIsInstance(data["error"].get("message"), str)
            self.assertTrue(data["error"]["message"])
        if revision is not ...:
            self.assertEqual(data["revision"], revision)
        return data

    def assert_no_forbidden_text(self, payload: bytes | str, values: list[str]) -> None:
        text = payload.decode("utf-8", "replace") if isinstance(payload, bytes) else payload
        for value in values:
            self.assertNotIn(value, text)


# --------------------------------------------------------------------------- HTTP integration tests


class HealthProjectCountHttpTests(ServerTestBase):
    def test_health_project_count_lightweight_matches_list_projects(self) -> None:
        root = self.make_temp_dir("dash-health-project-count-")
        build_mixed_project_count_root(root)
        compare_config = DashboardConfig(
            data_root=root,
            static_root=self.static_root,
            clock=lambda: FIXED_NOW,
            port=0,
        )
        expected_ids = [entry.project_id for entry in store.list_projects(compare_config)]
        self.assertEqual(expected_ids, MIXED_PROJECT_IDS)
        self.assertEqual(len(expected_ids), 4)

        server = self.start_server(data_root=root)
        with mock.patch.object(
            store,
            "safe_read_bytes",
            side_effect=AssertionError("health must not read state/config content"),
        ), mock.patch.object(
            store,
            "load_snapshot",
            side_effect=AssertionError("health must not load snapshots"),
        ), mock.patch.object(
            store,
            "build_index",
            side_effect=AssertionError("health must not build SnapshotIndex"),
        ), mock.patch.object(
            store,
            "list_projects",
            side_effect=AssertionError("health must not call eager list_projects"),
        ):
            response = self.request(server, "GET", "/api/health")
        self.assertEqual(response.status, 200)
        self.assert_security_headers(response)
        payload = self.assert_envelope(response, ok=True, revision=None)["data"]
        self.assertEqual(payload["project_count"], len(expected_ids))
        self.assertEqual(payload["project_count"], 4)

    def test_health_project_count_guard_isolated(self) -> None:
        guard = self.enterContext(RepositoryWriteGuard(allowed_roots=(self.root,)))
        server = self.start_server(data_root=self.root)
        response = self.request(server, "GET", "/api/health")
        self.assertEqual(response.status, 200)
        self.assertEqual(guard.violations, [])


class HttpRouteContractTests(ServerTestBase):
    def test_health_and_head_etag_behavior(self) -> None:
        guard = self.enterContext(RepositoryWriteGuard(allowed_roots=(self.root,)))
        server = self.start_server()
        response = self.request(server, "GET", "/api/health")
        self.assertEqual(response.status, 200)
        self.assert_security_headers(response)
        self.assertEqual(response.header("cache-control"), "no-store")
        self.assertIsNotNone(response.header("etag"))
        data = self.assert_envelope(response, ok=True, revision=None)
        payload = data["data"]
        self.assertEqual(payload["service"], "dashboard")
        self.assertIs(payload["read_only"], True)
        self.assertEqual(payload["version"], DASHBOARD_VERSION)
        self.assertEqual(payload["api_version"], API_VERSION)
        self.assertIs(payload["loopback_only"], True)
        self.assertEqual(payload["project_count"], 1)
        self.assertEqual(payload["route_phases"], list(server.registry.loaded_phases))
        self.assert_no_forbidden_text(
            response.body,
            [str(self.root), "/home/", ".autonomous", "plugin_token_sha256", ".runtime-token"],
        )

        head = self.request(server, "HEAD", "/api/health")
        self.assertEqual(head.status, 200)
        self.assertEqual(head.body, b"")
        self.assertEqual(head.header("content-type"), response.header("content-type"))
        self.assertEqual(head.header("cache-control"), "no-store")
        self.assertEqual(head.header("etag"), response.header("etag"))
        self.assertEqual(head.header("content-length"), str(len(response.body)))
        self.assert_security_headers(head)

        etag = response.header("etag")
        assert etag is not None
        not_modified = self.request(
            server, "GET", "/api/health", headers={"If-None-Match": etag}
        )
        self.assertEqual(not_modified.status, 304)
        self.assertEqual(not_modified.body, b"")
        self.assertEqual(not_modified.header("etag"), etag)
        self.assertEqual(not_modified.header("cache-control"), "no-store")
        self.assertIsNone(not_modified.header("content-length"))
        self.assert_security_headers(not_modified)

        head_not_modified = self.request(
            server, "HEAD", "/api/health", headers={"If-None-Match": etag}
        )
        self.assertEqual(head_not_modified.status, 304)
        self.assertEqual(head_not_modified.body, b"")
        self.assertEqual(head_not_modified.header("etag"), etag)

        star = self.request(server, "GET", "/api/health", headers={"If-None-Match": "*"})
        self.assertEqual(star.status, 304)
        weak = self.request(
            server, "GET", "/api/health", headers={"If-None-Match": "W/" + etag}
        )
        self.assertEqual(weak.status, 200)
        self.assertEqual(len(weak.body), len(response.body))

        unknown = self.request(server, "GET", "/api/unknown")
        self.assertEqual(unknown.status, 404)
        self.assert_security_headers(unknown)
        self.assertEqual(unknown.header("cache-control"), "no-store")
        self.assertIsNone(unknown.header("etag"))
        error_data = self.assert_envelope(unknown, ok=False, revision=None)
        self.assertEqual(error_data["error"]["code"], "not_found")

        query_rejected = self.request(server, "GET", "/api/health?foo=bar")
        self.assertEqual(query_rejected.status, 400)
        query_data = self.assert_envelope(query_rejected, ok=False, revision=None)
        self.assertEqual(query_data["error"]["code"], "invalid_request")
        self.assertIsNone(query_rejected.header("etag"))
        self.assertEqual(guard.violations, [])

    def test_phase2_json_endpoints_contract_and_no_writes(self) -> None:
        guard = self.enterContext(RepositoryWriteGuard(allowed_roots=(self.root,)))
        before_root = fingerprint_tree(self.root)
        server = self.start_server()
        pid = self.project_id
        revision_prefix = "sha256:"

        projects = self.request(server, "GET", "/api/projects")
        self.assertEqual(projects.status, 200)
        projects_data = self.assert_envelope(projects, ok=True, revision=None)
        self.assertEqual(projects_data["data"]["count"], 1)
        self.assertEqual(projects_data["data"]["projects"][0]["project_id"], pid)
        self.assertTrue(projects_data["data"]["lightweight_note"])

        documents_response = self.request(
            server, "GET", f"/api/projects/{pid}/documents"
        )
        self.assertEqual(documents_response.status, 200)
        documents_data = self.assert_envelope(
            documents_response, ok=True
        )
        self.assertGreaterEqual(documents_data["data"]["count"], 1)
        doc_id = documents_data["data"]["documents"][0]["doc_id"]

        endpoints = [
            ("/api/projects", None),
            (f"/api/projects/{pid}", "project"),
            (f"/api/projects/{pid}/health", "health"),
            (f"/api/projects/{pid}/model-lock", "model_lock"),
            (f"/api/projects/{pid}/agents", "agents"),
            (f"/api/projects/{pid}/delegations", "delegations"),
            (f"/api/projects/{pid}/activity?limit=5", "activity"),
            (f"/api/projects/{pid}/documents", "documents"),
            (f"/api/projects/{pid}/documents/{doc_id}", "document"),
        ]
        forbidden = [
            str(self.root),
            "ses_fixture",
            "plugin_token_sha256",
            "CANARY",
            ".runtime-token",
        ]
        for path, kind in endpoints:
            with self.subTest(path=path):
                response = self.request(server, "GET", path)
                self.assertEqual(response.status, 200)
                self.assert_security_headers(response)
                self.assertEqual(response.header("cache-control"), "no-store")
                self.assertIsNotNone(response.header("etag"))
                expected_revision = None if kind is None else ...
                envelope = self.assert_envelope(
                    response, ok=True, revision=expected_revision
                )
                if kind is not None:
                    self.assertTrue(str(envelope["revision"]).startswith(revision_prefix))
                self.assert_no_forbidden_text(response.body, forbidden)
                payload = envelope["data"]
                if kind == "project":
                    self.assertEqual(payload["project_id"], pid)
                    self.assertEqual(
                        set(payload.keys()), set(config_module.PROJECT_DETAIL_FIELDS)
                    )
                elif kind == "health":
                    self.assertEqual(payload["project_id"], pid)
                    self.assertIn("validation", payload)
                    self.assertIn("model_consistency", payload)
                    self.assertIn("engine", payload)
                    self.assertIn("limitations", payload)
                elif kind == "model_lock":
                    self.assertEqual(payload["project_id"], pid)
                    self.assertEqual(payload["status"], "OK")
                    self.assertIn("consistency", payload)
                    self.assertIn("limitations", payload)
                elif kind == "agents":
                    self.assertEqual(payload["project_id"], pid)
                    self.assertEqual(payload["agent_count"], 29)
                    self.assertEqual(len(payload["agents"]), 29)
                elif kind == "delegations":
                    self.assertEqual(payload["project_id"], pid)
                    self.assertIn("delegations", payload)
                    self.assertIn("tree", payload)
                    self.assertIn("note", payload)
                elif kind == "activity":
                    self.assertEqual(payload["project_id"], pid)
                    self.assertEqual(payload["limit"], 5)
                    self.assertEqual(payload["order"], "newest_first")
                    self.assertLessEqual(payload["count"], 5)
                    self.assertGreater(payload["total_history"], 0)
                elif kind == "documents":
                    self.assertEqual(payload["project_id"], pid)
                    self.assertIn("documents", payload)
                elif kind == "document":
                    self.assertEqual(payload["project_id"], pid)
                    self.assertEqual(payload["doc_id"], doc_id)
                    self.assertTrue(payload["derived"])
                    self.assertFalse(payload["authoritative"])
                    self.assertIn("derived_label", payload)

                # HEAD must return identical status/headers with an empty body.
                head = self.request(server, "HEAD", path)
                self.assertEqual(head.status, 200)
                self.assertEqual(head.body, b"")
                self.assertEqual(head.header("etag"), response.header("etag"))
                self.assertEqual(head.header("content-type"), response.header("content-type"))
                self.assertEqual(head.header("cache-control"), "no-store")
                self.assertEqual(head.header("content-length"), str(len(response.body)))
                self.assert_security_headers(head)

        # 400/404 mappings with structured envelopes.
        error_cases = [
            ("/api/projects/missing-project", 404, "project_not_found"),
            ("/api/projects/bad!id", 400, "invalid_project_id"),
            (
                f"/api/projects/{pid}/activity?limit=0",
                400,
                "invalid_filter",
            ),
            (
                f"/api/projects/{pid}/activity?limit=1&limit=2",
                400,
                "invalid_request",
            ),
            (
                f"/api/projects/{pid}/activity?unknown=1",
                400,
                "invalid_request",
            ),
            (
                f"/api/projects/{pid}/activity?before=bad",
                400,
                "invalid_cursor",
            ),
            (
                f"/api/projects/{pid}/documents?x=1",
                400,
                "invalid_request",
            ),
            (
                f"/api/projects/{pid}/documents/not-allowlisted.txt",
                400,
                "document_not_allowed",
            ),
            (
                f"/api/projects/{pid}/documents/QUALITY/missing.md",
                404,
                "document_not_found",
            ),
        ]
        for path, status, code in error_cases:
            with self.subTest(error_path=path):
                err_response = self.request(server, "GET", path)
                self.assertEqual(err_response.status, status)
                self.assert_security_headers(err_response)
                self.assertEqual(err_response.header("cache-control"), "no-store")
                self.assertIsNone(err_response.header("etag"))
                env = self.assert_envelope(err_response, ok=False)
                self.assertEqual(env["error"]["code"], code)
                self.assert_no_forbidden_text(
                    err_response.body,
                    [str(self.root), "Traceback", "File \"", ".runtime-token"],
                )

        # Mutating/unknown methods are 405 before route resolution, with Allow.
        for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE"):
            for path in ("/api/projects", "/", "/unknown"):
                with self.subTest(method=method, path=path):
                    resp = self.request(server, method, path)
                    self.assertEqual(resp.status, 405)
                    self.assertEqual(resp.header("allow"), "GET, HEAD")
                    self.assert_security_headers(resp)
                    self.assertEqual(resp.header("cache-control"), "no-store")
                    self.assertIsNone(resp.header("etag"))
                    env = self.assert_envelope(resp, ok=False, revision=None)
                    self.assertEqual(env["error"]["code"], "method_not_allowed")

        # No state or fixture file was created/modified by any read request.
        after_root = fingerprint_tree(self.root)
        self.assertEqual(before_root, after_root)
        self.assertEqual(guard.violations, [])

    def test_api_etag_changes_after_state_change_never_stale(self) -> None:
        state_path = self.root / ".autonomous" / "projects" / self.project_id / "state.json"
        original = state_path.read_bytes()
        try:
            server = self.start_server()
            first = self.request(server, "GET", "/api/projects")
            self.assertEqual(first.status, 200)
            etag_first = first.header("etag")
            assert etag_first is not None
            state = read_json(state_path)
            state["updated_at"] = "2026-12-30T12:59:59+00:00"
            state_path.write_text(
                json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )
            stale = self.request(
                server, "GET", "/api/projects", headers={"If-None-Match": etag_first}
            )
            self.assertEqual(stale.status, 200)
            self.assertNotEqual(stale.header("etag"), etag_first)
            self.assertNotIn(str(self.root), stale.text())
        finally:
            state_path.write_bytes(original)

    def test_real_repository_write_free_and_temp_isolation(self) -> None:
        """Read routes produce zero in-process repo writes; temp root is stable.

        The audit-hook write guard rejects/records any write targeting the real
        repository root outside allowed temp roots; external process writes are
        not observed.  A fixed non-secret allowlist snapshot verifies dashboard
        production files are unchanged.
        """
        before_real = snapshot_stable_repository(REPO_ROOT)
        before_temp = fingerprint_tree(self.root)
        guard = self.enterContext(RepositoryWriteGuard(allowed_roots=(self.root,)))
        server = self.start_server()
        pid = self.project_id
        self.assertEqual(self.request(server, "GET", "/api/health").status, 200)
        self.assertEqual(self.request(server, "GET", "/api/projects").status, 200)
        self.assertEqual(
            self.request(server, "GET", f"/api/projects/{pid}").status, 200
        )
        self.assertEqual(
            self.request(server, "GET", f"/api/projects/{pid}/activity?limit=10").status,
            200,
        )
        self.assertEqual(self.request(server, "GET", "/").status, 200)
        self.assertEqual(self.request(server, "GET", "/static/assets/app.css").status, 200)
        self.assertTrue(server.wait_for_idle(timeout=3.0))
        after_temp = fingerprint_tree(self.root)
        after_real = snapshot_stable_repository(REPO_ROOT)
        self.assertEqual(before_temp, after_temp)
        self.assertEqual(before_real, after_real)
        self.assertEqual(guard.violations, [])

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


class HttpTransportSecurityTests(ServerTestBase):
    def test_host_and_origin_validation(self) -> None:
        server = self.start_server()
        port = server.port
        valid_hosts = [
            f"127.0.0.1:{port}",
            f"localhost:{port}",
            f"[::1]:{port}",
        ]
        for host in valid_hosts:
            with self.subTest(valid_host=host):
                raw = raw_exchange(
                    port, raw_payload("GET", "/api/health", host=host)
                )
                response = parse_raw_response(raw)
                self.assertEqual(response.status, 200)
                self.assert_security_headers(response)
                self.assert_envelope(response, ok=True, revision=None)

        bad_hosts = [
            None,
            "",
            f"evil.example:{port}",
            f"127.0.0.1:{port + 1}",
            f"localhost:{port + 1}",
            "127.0.0.1",
            f"::1:{port}",
            f"localhost.:{port}",
            f"127.0.0.1:{port}, evil.example",
        ]
        for host in bad_hosts:
            with self.subTest(bad_host=host):
                if host is None:
                    payload = b"GET /api/health HTTP/1.1\r\n\r\n"
                else:
                    payload = raw_payload("GET", "/api/health", host=host)
                response = parse_raw_response(raw_exchange(port, payload))
                self.assertEqual(response.status, 403)
                self.assert_security_headers(response)
                self.assertEqual(response.header("cache-control"), "no-store")
                self.assertIsNone(response.header("etag"))
                env = self.assert_envelope(response, ok=False, revision=None)
                self.assertEqual(env["error"]["code"], "forbidden_host")

        duplicate_host_payload = (
            f"GET /api/health HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\n"
            f"Host: 127.0.0.1:{port}\r\n\r\n"
        ).encode("latin-1")
        duplicate = parse_raw_response(raw_exchange(port, duplicate_host_payload))
        self.assertEqual(duplicate.status, 403)
        self.assertEqual(duplicate.json()["error"]["code"], "forbidden_host")

        valid_origins = [f"http://{host}" for host in valid_hosts]
        for origin in valid_origins:
            with self.subTest(valid_origin=origin):
                response = parse_raw_response(
                    raw_exchange(
                        port,
                        raw_payload(
                            "GET",
                            "/api/health",
                            host=f"127.0.0.1:{port}",
                            origin=origin,
                        ),
                    )
                )
                self.assertEqual(response.status, 200)

        bad_origins = [
            "http://evil.example",
            "null",
            "file:///etc/passwd",
            f"https://127.0.0.1:{port}",
            f"http://127.0.0.1:{port + 1}",
            f"http://127.0.0.1:{port}/path",
            f"http://localhost:{port + 2}",
            "",
        ]
        for origin in bad_origins:
            with self.subTest(bad_origin=origin):
                response = parse_raw_response(
                    raw_exchange(
                        port,
                        raw_payload(
                            "GET",
                            "/api/health",
                            host=f"127.0.0.1:{port}",
                            origin=origin,
                        ),
                    )
                )
                self.assertEqual(response.status, 403)
                self.assert_security_headers(response)
                env = self.assert_envelope(response, ok=False, revision=None)
                self.assertEqual(env["error"]["code"], "forbidden_origin")

        duplicate_origin = (
            f"GET /api/health HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\n"
            f"Origin: http://127.0.0.1:{port}\r\n"
            f"Origin: http://127.0.0.1:{port}\r\n\r\n"
        ).encode("latin-1")
        origin_dup = parse_raw_response(raw_exchange(port, duplicate_origin))
        self.assertEqual(origin_dup.status, 403)
        self.assertEqual(origin_dup.json()["error"]["code"], "forbidden_origin")

        # Host is validated before method and Origin.
        foreign_post = parse_raw_response(
            raw_exchange(
                port,
                raw_payload(
                    "POST",
                    "/api/projects",
                    host=f"evil.example:{port}",
                    origin="http://evil.example",
                ),
            )
        )
        self.assertEqual(foreign_post.status, 403)
        self.assertEqual(foreign_post.json()["error"]["code"], "forbidden_host")

        post_valid = parse_raw_response(
            raw_exchange(
                port,
                raw_payload("POST", "/api/projects", host=f"127.0.0.1:{port}"),
            )
        )
        self.assertEqual(post_valid.status, 405)
        self.assertEqual(post_valid.header("allow"), "GET, HEAD")

        # Incoming Cookie/Authorization headers never produce response cookies/auth.
        arbitrary = parse_raw_response(
            raw_exchange(
                port,
                raw_payload(
                    "GET",
                    "/api/health",
                    host=f"127.0.0.1:{port}",
                    headers={
                        "Cookie": "session=secret",
                        "Authorization": "Bearer secret",
                    },
                ),
            )
        )
        self.assertEqual(arbitrary.status, 200)
        self.assert_security_headers(arbitrary)

    def test_request_limits_malformed_targets_and_content_type(self) -> None:
        server = self.start_server()
        port = server.port
        host = f"127.0.0.1:{port}"

        def exchange(payload: bytes) -> Response:
            return parse_raw_response(raw_exchange(port, payload))

        long_request_line = (
            f"GET /{('a' * 8200)} HTTP/1.1\r\nHost: {host}\r\n\r\n"
        ).encode("latin-1")
        resp = exchange(long_request_line)
        self.assertEqual(resp.status, 413)
        env = self.assert_envelope(resp, ok=False, revision=None)
        self.assertEqual(env["error"]["code"], "payload_too_large")

        huge_header = (
            f"GET /api/health HTTP/1.1\r\nHost: {host}\r\n"
            f"X-Big: {'a' * 17000}\r\n\r\n"
        ).encode("latin-1")
        resp = exchange(huge_header)
        self.assertEqual(resp.status, 413)
        self.assertEqual(resp.json()["error"]["code"], "payload_too_large")

        too_many_headers = [f"GET /api/health HTTP/1.1", f"Host: {host}"]
        too_many_headers.extend(f"X-{i}: v" for i in range(101))
        resp = exchange(("\r\n".join(too_many_headers) + "\r\n\r\n").encode("latin-1"))
        self.assertEqual(resp.status, 400)
        self.assertEqual(resp.json()["error"]["code"], "invalid_request")

        long_path = f"GET /{'a' * 2050} HTTP/1.1\r\nHost: {host}\r\n\r\n".encode("latin-1")
        resp = exchange(long_path)
        self.assertEqual(resp.status, 400)
        self.assertEqual(resp.json()["error"]["code"], "invalid_request")

        long_query = (
            f"GET /api/health?x={'a' * 2050} HTTP/1.1\r\nHost: {host}\r\n\r\n"
        ).encode("latin-1")
        resp = exchange(long_query)
        self.assertEqual(resp.status, 400)
        self.assertEqual(resp.json()["error"]["code"], "invalid_request")

        many_params = "&".join(f"p{i}=1" for i in range(33))
        resp = exchange(
            f"GET /api/health?{many_params} HTTP/1.1\r\nHost: {host}\r\n\r\n".encode(
                "latin-1"
            )
        )
        self.assertEqual(resp.status, 400)
        self.assertEqual(resp.json()["error"]["code"], "invalid_request")

        oversized_body = (
            f"GET /api/health HTTP/1.1\r\nHost: {host}\r\n"
            f"Content-Type: application/json\r\n"
            f"Content-Length: {config_module.HTTP_MAX_BODY_BYTES + 1}\r\n\r\n"
        ).encode("latin-1")
        resp = exchange(oversized_body)
        self.assertEqual(resp.status, 413)
        self.assertEqual(resp.json()["error"]["code"], "payload_too_large")

        huge_digit_content_length = (
            f"GET /api/health HTTP/1.1\r\nHost: {host}\r\n"
            f"Content-Type: application/json\r\n"
            f"Content-Length: {'9' * 5000}\r\n\r\n"
        ).encode("latin-1")
        resp = exchange(huge_digit_content_length)
        self.assertIn(resp.status, (400, 413))
        self.assert_security_headers(resp)
        self.assertEqual(resp.header("cache-control"), "no-store")
        env = self.assert_envelope(resp, ok=False, revision=None)
        self.assertIn(env["error"]["code"], ("invalid_request", "payload_too_large"))
        self.assertNotEqual(env["error"]["code"], "internal_error")

        unsupported_type = (
            f"GET /api/health HTTP/1.1\r\nHost: {host}\r\n"
            f"Content-Type: text/plain\r\nContent-Length: 4\r\n\r\nabcd"
        ).encode("latin-1")
        resp = exchange(unsupported_type)
        self.assertEqual(resp.status, 415)
        self.assertEqual(resp.json()["error"]["code"], "unsupported_media_type")

        supported_body = (
            f"GET /api/health HTTP/1.1\r\nHost: {host}\r\n"
            f"Content-Type: application/json; charset=utf-8\r\n"
            f"Content-Length: 2\r\n\r\n{{}}"
        ).encode("latin-1")
        resp = exchange(supported_body)
        self.assertEqual(resp.status, 200)
        self.assert_envelope(resp, ok=True, revision=None)

        malformed_cases = [
            b"BADLINE\r\n\r\n",
            f"GET /api/health\r\nHost: {host}\r\n\r\n".encode("latin-1"),
            f"GET /api/health HTTP/9.9\r\nHost: {host}\r\n\r\n".encode("latin-1"),
            f"GET http://evil/api/health HTTP/1.1\r\nHost: {host}\r\n\r\n".encode("latin-1"),
            f"GET /api/health#frag HTTP/1.1\r\nHost: {host}\r\n\r\n".encode("latin-1"),
            f"GET /api/health HTTP/1.1\r\nHost: {host}\r\nBadHeader\r\n\r\n".encode("latin-1"),
            f"GET /api/health HTTP/1.1\r\nHost: {host}\r\n"
            f"Content-Length: abc\r\n\r\n".encode("latin-1"),
            f"GET /api/health HTTP/1.1\r\nHost: {host}\r\n"
            f"Content-Length: 1\r\nContent-Length: 1\r\n\r\n".encode("latin-1"),
            f"GET /api/health HTTP/1.1\r\nHost: {host}\r\n"
            f"Transfer-Encoding: chunked\r\n\r\n".encode("latin-1"),
        ]
        for payload in malformed_cases:
            with self.subTest(payload=payload[:50]):
                resp = exchange(payload)
                self.assertEqual(resp.status, 400)
                self.assert_security_headers(resp)
                env = self.assert_envelope(resp, ok=False, revision=None)
                self.assertEqual(env["error"]["code"], "invalid_request")

        path_cases = [
            ("/api/projects/../health", "path_traversal"),
            ("/api/%2e%2e/health", "encoded_path"),
            ("/api\\health", "backslash_path"),
            ("//api/health", "duplicate_slash"),
        ]
        for target, expected_code in path_cases:
            with self.subTest(target=target):
                resp = exchange(
                    f"GET {target} HTTP/1.1\r\nHost: {host}\r\n\r\n".encode("latin-1")
                )
                self.assertEqual(resp.status, 400)
                self.assertEqual(resp.json()["error"]["code"], expected_code)

        http10 = parse_raw_response(
            raw_exchange(
                port,
                raw_payload("GET", "/api/health", host=host, version="HTTP/1.0"),
            )
        )
        self.assertEqual(http10.status, 200)

    def test_static_serving_mime_symlink_traversal_and_cache(self) -> None:
        static_root = self.make_static_root(
            {
                "assets/plain.js": "export const p = 1;\n",
                "data.json": '{"ok":true}\n',
                "icon.svg": "<svg xmlns='http://www.w3.org/2000/svg'></svg>\n",
                "note.txt": "hello\n",
                "script.sh": "#!/bin/sh\necho unsafe\n",
                ".hidden": "hidden\n",
                ".env": "CANARY_ENV_SECRET=1\n",
                "adir/inner.js": "export const inner = 1;\n",
            }
        )
        outside_dir = self.make_temp_dir("dash-http-outside-")
        outside_file = outside_dir / "outside.css"
        outside_file.write_text("/* CANARY-OUTSIDE-STATIC */\n", encoding="utf-8")
        (static_root / "evil.css").symlink_to(outside_file)
        (static_root / "linkdir").symlink_to(outside_dir, target_is_directory=True)
        server = self.start_server(static_root=static_root)
        port = server.port
        host = f"127.0.0.1:{port}"

        index = self.request(server, "GET", "/")
        self.assertEqual(index.status, 200)
        self.assert_security_headers(index)
        self.assertEqual(index.header("content-type"), "text/html; charset=utf-8")
        self.assertEqual(index.header("cache-control"), "public, max-age=60")
        self.assertIsNotNone(index.header("etag"))
        self.assertIn(b"<main>", index.body)
        index_head = self.request(server, "HEAD", "/")
        self.assertEqual(index_head.status, 200)
        self.assertEqual(index_head.body, b"")
        self.assertEqual(index_head.header("content-length"), str(len(index.body)))
        self.assertEqual(index_head.header("etag"), index.header("etag"))

        mime_cases = {
            "/static/assets/app.css": "text/css; charset=utf-8",
            "/static/assets/module.mjs": "text/javascript; charset=utf-8",
            "/static/assets/plain.js": "text/javascript; charset=utf-8",
            "/static/data.json": "application/json; charset=utf-8",
            "/static/icon.svg": "image/svg+xml",
            "/static/note.txt": "text/plain; charset=utf-8",
        }
        etags: dict[str, str] = {}
        for path, expected_type in mime_cases.items():
            with self.subTest(path=path):
                resp = self.request(server, "GET", path)
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.header("content-type"), expected_type)
                self.assertEqual(resp.header("cache-control"), "public, max-age=60")
                self.assert_security_headers(resp)
                self.assertNotEqual(resp.header("etag"), None)
                etags[path] = resp.header("etag") or ""
                head = self.request(server, "HEAD", path)
                self.assertEqual(head.status, 200)
                self.assertEqual(head.body, b"")
                self.assertEqual(head.header("content-length"), str(len(resp.body)))
                self.assertEqual(head.header("etag"), resp.header("etag"))

        mjs = self.request(server, "GET", "/static/assets/module.mjs")
        mjs_etag = mjs.header("etag")
        assert mjs_etag is not None
        mjs_304 = self.request(
            server,
            "GET",
            "/static/assets/module.mjs",
            headers={"If-None-Match": mjs_etag},
        )
        self.assertEqual(mjs_304.status, 304)
        self.assertEqual(mjs_304.body, b"")
        self.assertEqual(mjs_304.header("etag"), mjs_etag)
        self.assertEqual(mjs_304.header("cache-control"), "public, max-age=60")
        self.assert_security_headers(mjs_304)

        # Rewriting the file changes the ETag and old If-None-Match never 304s.
        module_path = static_root / "assets" / "module.mjs"
        module_path.write_text("export const value = 99;\n", encoding="utf-8")
        fresh = self.request(
            server,
            "GET",
            "/static/assets/module.mjs",
            headers={"If-None-Match": mjs_etag},
        )
        self.assertEqual(fresh.status, 200)
        self.assertNotEqual(fresh.header("etag"), mjs_etag)
        self.assertIn(b"99", fresh.body)

        not_found_cases = [
            "/static/missing.mjs",
            "/static/script.sh",
            "/static/adir",
            "/static/adir/",
            "/static/linkdir",
            "/static/linkdir/outside.css",
        ]
        for path in not_found_cases:
            with self.subTest(not_found=path):
                resp = self.request(server, "GET", path)
                self.assertIn(resp.status, (400, 404))
                self.assertEqual(resp.header("content-type"), http_module.HTTP_JSON_CONTENT_TYPE)
                self.assertEqual(resp.header("cache-control"), "no-store")
                self.assertIsNone(resp.header("etag"))
                self.assert_security_headers(resp)
                self.assert_no_forbidden_text(
                    resp.body, ["CANARY-OUTSIDE-STATIC", "CANARY_ENV_SECRET"]
                )

        if (self.request(server, "GET", "/static/script.sh")).status == 404:
            self.assertEqual(
                self.request(server, "GET", "/static/script.sh").json()["error"]["code"],
                "not_found",
            )

        for path in ("/static/evil.css", "/static/linkdir/outside.css"):
            with self.subTest(symlink=path):
                resp = self.request(server, "GET", path)
                self.assertEqual(resp.status, 400)
                env = self.assert_envelope(resp, ok=False, revision=None)
                self.assertEqual(env["error"]["code"], "symlink_rejected")
                self.assert_no_forbidden_text(resp.body, ["CANARY-OUTSIDE-STATIC"])

        hidden = self.request(server, "GET", "/static/.hidden")
        self.assertEqual(hidden.status, 400)
        self.assertEqual(hidden.json()["error"]["code"], "forbidden_path")
        secret = self.request(server, "GET", "/static/.env")
        self.assertEqual(secret.status, 400)
        self.assertEqual(secret.json()["error"]["code"], "secret_path_rejected")
        self.assert_no_forbidden_text(secret.body, ["CANARY_ENV_SECRET"])

        raw_cases = [
            ("/static/../outside.css", "path_traversal"),
            ("/static/%2e%2e/outside.css", "encoded_path"),
            ("/static/..%2foutside.css", "encoded_path"),
            ("/static/a\\b.css", "backslash_path"),
            ("/static//index.html", "duplicate_slash"),
        ]
        for target, expected_code in raw_cases:
            with self.subTest(raw_target=target):
                resp = parse_raw_response(
                    raw_exchange(
                        port,
                        f"GET {target} HTTP/1.1\r\nHost: {host}\r\n\r\n".encode(
                            "latin-1"
                        ),
                    )
                )
                self.assertEqual(resp.status, 400)
                self.assertEqual(resp.json()["error"]["code"], expected_code)
                self.assert_no_forbidden_text(resp.body, ["CANARY-OUTSIDE-STATIC"])

        # Missing static root/index -> 404 JSON error, no directory listing.
        empty_static = self.make_temp_dir("dash-http-empty-static-")
        empty_server = self.start_server(static_root=empty_static)
        root_missing = self.request(empty_server, "GET", "/")
        self.assertEqual(root_missing.status, 404)
        self.assertEqual(
            root_missing.json()["error"]["code"], "not_found"
        )
        self.assertEqual(root_missing.header("cache-control"), "no-store")

        # Static cache policy never leaks onto API responses.
        api = self.request(server, "GET", "/api/health")
        self.assertEqual(api.header("cache-control"), "no-store")
        self.assertNotIn("public", api.header("cache-control") or "")


class SseHttpIntegrationTests(ServerTestBase):
    def test_sse_headers_head_no_subscription_cap_and_cleanup(self) -> None:
        server = self.start_server()
        port = server.port
        pid = self.project_id
        host = f"127.0.0.1:{port}"

        sock, status, headers, rest = open_sse_socket(
            port,
            raw_payload("GET", f"/api/projects/{pid}/events", host=host),
        )
        try:
            response = Response(status, headers, rest)
            self.assertEqual(status, 200)
            self.assert_security_headers(response)
            self.assertEqual(
                response.header("content-type"), "text/event-stream; charset=utf-8"
            )
            self.assertEqual(response.header("cache-control"), "no-store")
            self.assertIsNone(response.header("etag"))
            self.assertIsNone(response.header("content-length"))
            frame_end = rest.find(b"\n\n")
            self.assertNotEqual(frame_end, -1, repr(rest))
            frame = parse_sse_frame(rest[: frame_end + 2])
            self.assertEqual(frame.get("event"), "connected")
            self.assertEqual(frame.get("retry"), "2000")
            self.assertIn("id", frame)
            connected = frame["data"]
            self.assertEqual(connected["project_id"], pid)
            self.assertIsInstance(connected["epoch"], str)
            self.assertEqual(connected["sequence"], 0)
            self.assertTrue(str(connected["revision"]).startswith("sha256:"))
            self.assertEqual(connected["timestamp"], FIXED_NOW_ISO)
            self.assertEqual(connected["retry_ms"], 2000)
        finally:
            sock.close()

        self.assertTrue(wait_until(lambda: server.broker.connection_count(pid) == 0))
        self.assertTrue(wait_until(lambda: server.broker.poller_count() == 0))
        self.assertTrue(server.wait_for_idle(timeout=3.0))
        poller_threads = [
            t
            for t in threading.enumerate()
            if t.is_alive() and t.name == f"dashboard-sse-poller-{pid}"
        ]
        self.assertEqual(poller_threads, [])

        # HEAD /events: same SSE headers, empty body, no subscription/poller.
        head_resp = parse_raw_response(
            raw_exchange(port, raw_payload("HEAD", f"/api/projects/{pid}/events", host=host))
        )
        self.assertEqual(head_resp.status, 200)
        self.assert_security_headers(head_resp)
        self.assertEqual(
            head_resp.header("content-type"), "text/event-stream; charset=utf-8"
        )
        self.assertEqual(head_resp.header("cache-control"), "no-store")
        self.assertEqual(head_resp.body, b"")
        self.assertIsNone(head_resp.header("content-length"))
        self.assertIsNone(head_resp.header("etag"))
        self.assertEqual(server.broker.connection_count(pid), 0)
        self.assertEqual(server.broker.poller_count(), 0)

        # GET unknown project -> structured JSON error (not an SSE stream).
        unknown = parse_raw_response(
            raw_exchange(
                port,
                raw_payload("GET", "/api/projects/unknown-project/events", host=host),
            )
        )
        self.assertEqual(unknown.status, 404)
        self.assertEqual(unknown.header("content-type"), http_module.HTTP_JSON_CONTENT_TYPE)
        self.assertEqual(unknown.json()["error"]["code"], "project_not_found")
        self.assert_security_headers(unknown)

        head_unknown = parse_raw_response(
            raw_exchange(
                port,
                raw_payload("HEAD", "/api/projects/unknown-project/events", host=host),
            )
        )
        self.assertEqual(head_unknown.status, 404)
        self.assertEqual(head_unknown.body, b"")
        self.assertEqual(
            head_unknown.header("content-type"), http_module.HTTP_JSON_CONTENT_TYPE
        )

        invalid_project = parse_raw_response(
            raw_exchange(
                port,
                raw_payload("GET", "/api/projects/bad!id/events", host=host),
            )
        )
        self.assertEqual(invalid_project.status, 400)
        self.assertEqual(invalid_project.json()["error"]["code"], "invalid_project_id")

        query_rejected = parse_raw_response(
            raw_exchange(
                port,
                raw_payload("GET", f"/api/projects/{pid}/events?x=1", host=host),
            )
        )
        self.assertEqual(query_rejected.status, 400)
        self.assertEqual(query_rejected.json()["error"]["code"], "invalid_request")

        # Per-project SSE cap 32: the 33rd stream returns structured 503 JSON.
        sockets: list[socket.socket] = []
        try:
            for _ in range(config_module.SSE_MAX_CONNECTIONS_PER_PROJECT):
                s, status_code, hdrs, rest = open_sse_socket(
                    port,
                    raw_payload("GET", f"/api/projects/{pid}/events", host=host),
                    timeout=4.0,
                )
                self.assertEqual(status_code, 200, msg=f"headers={hdrs} body={rest[:200]!r}")
                self.assertEqual(hdrs.get("content-type"), "text/event-stream; charset=utf-8")
                sockets.append(s)
            self.assertEqual(
                server.broker.connection_count(pid),
                config_module.SSE_MAX_CONNECTIONS_PER_PROJECT,
            )
            overload = parse_raw_response(
                raw_exchange(
                    port,
                    raw_payload("GET", f"/api/projects/{pid}/events", host=host),
                )
            )
            self.assertEqual(overload.status, 503)
            self.assertEqual(
                overload.header("content-type"), http_module.HTTP_JSON_CONTENT_TYPE
            )
            self.assert_security_headers(overload)
            self.assertIsNone(overload.header("etag"))
            env = overload.json()
            self.assertFalse(env["ok"])
            self.assertEqual(env["error"]["code"], "service_unavailable")
            self.assertEqual(
                env["error"]["details"], {"reason": "sse_connection_cap", "cap": 32}
            )
            self.assertNotEqual(
                overload.header("content-type"), "text/event-stream; charset=utf-8"
            )
        finally:
            for s in sockets:
                s.close()
        self.assertTrue(wait_until(lambda: server.broker.connection_count(pid) == 0, timeout=5.0))
        self.assertTrue(wait_until(lambda: server.broker.poller_count() == 0, timeout=5.0))
        self.assertTrue(server.wait_for_idle(timeout=4.0))

    def test_sse_write_timeout_marks_and_unsubscribes_and_head_no_subscribe(self) -> None:
        class FakeSubscription:
            def __init__(self) -> None:
                self.subscription_id = 1
                self._closed = False
                self._lock = threading.Lock()
                self.mark_timeout_called = False
                self.unsubscribe_called = False
                self.closed_event = threading.Event()
                self.unsubscribe_event = threading.Event()
                self.frame = b"data: " + (b"x" * 2_000_000) + b"\n\n"

            @property
            def closed(self) -> bool:
                with self._lock:
                    return self._closed

            def get_frame(self, timeout: float | None = None) -> bytes:
                del timeout
                return self.frame

            def mark_write_timeout(self) -> bool:
                self.mark_timeout_called = True
                with self._lock:
                    self._closed = True
                self.closed_event.set()
                return True

            def unsubscribe(self) -> bool:
                self.unsubscribe_called = True
                with self._lock:
                    self._closed = True
                self.unsubscribe_event.set()
                return True

        class FakeBroker:
            def __init__(self) -> None:
                self.subscriptions: list[FakeSubscription] = []
                self.subscribe_calls = 0
                self.closed = False
                self.eviction_hook = None

            def subscribe(self, project_id: str, *, last_event_id: str | None = None) -> FakeSubscription:
                del project_id, last_event_id
                self.subscribe_calls += 1
                sub = FakeSubscription()
                self.subscriptions.append(sub)
                return sub

            def set_eviction_hook(self, hook: Any) -> None:
                self.eviction_hook = hook

            def close(self) -> None:
                self.closed = True

        fake_broker = FakeBroker()
        server = self.start_server(
            broker=fake_broker,
            read_timeout=2.0,
            write_timeout=0.05,
        )
        host = f"127.0.0.1:{server.port}"
        sock = socket.create_connection(("127.0.0.1", server.port), timeout=3.0)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
            sock.sendall(
                raw_payload(
                    "GET",
                    f"/api/projects/{self.project_id}/events",
                    host=host,
                )
            )
            # Do not read: the huge frame blocks and hits the socket write timeout.
            self.assertTrue(
                wait_until(lambda: len(fake_broker.subscriptions) == 1, timeout=2.0)
            )
            sub = fake_broker.subscriptions[0]
            self.assertTrue(sub.closed_event.wait(3.0), "expected SSE write timeout")
            self.assertTrue(sub.mark_timeout_called)
            self.assertTrue(sub.unsubscribe_event.wait(3.0), "expected unsubscribe cleanup")
            self.assertTrue(sub.unsubscribe_called)
        finally:
            sock.close()
        self.assertTrue(server.wait_for_idle(timeout=3.0))

        class HeadBroker:
            def __init__(self) -> None:
                self.subscribe_calls = 0

            def subscribe(self, *args: Any, **kwargs: Any) -> Any:
                self.subscribe_calls += 1
                raise AssertionError("HEAD must not subscribe")

            def set_eviction_hook(self, hook: Any) -> None:
                del hook

            def close(self) -> None:
                return None

        head_broker = HeadBroker()
        head_server = self.start_server(broker=head_broker)
        head_host = f"127.0.0.1:{head_server.port}"
        response = parse_raw_response(
            raw_exchange(
                head_server.port,
                raw_payload(
                    "HEAD",
                    f"/api/projects/{self.project_id}/events",
                    host=head_host,
                ),
            )
        )
        self.assertEqual(response.status, 200)
        self.assertEqual(
            response.header("content-type"), "text/event-stream; charset=utf-8"
        )
        self.assertEqual(response.body, b"")
        self.assertEqual(head_broker.subscribe_calls, 0)


class HttpLimitsAndErrorsTests(ServerTestBase):
    def test_worker_cap_and_slow_client_timeouts(self) -> None:
        # Slow/idle clients time out and release workers.
        server = self.start_server(read_timeout=0.15, write_timeout=0.15)
        host = f"127.0.0.1:{server.port}"

        idle = socket.create_connection(("127.0.0.1", server.port), timeout=1.0)
        self.assertTrue(wait_until(lambda: server.active_connections == 1, timeout=1.0))
        idle.settimeout(1.0)
        try:
            data = idle.recv(1024)
        except (ConnectionResetError, OSError):
            data = b""
        idle.close()
        self.assertEqual(data, b"")
        self.assertTrue(server.wait_for_idle(timeout=2.0))

        slow_header = socket.create_connection(("127.0.0.1", server.port), timeout=1.0)
        slow_header.sendall(f"GET /api/health HTTP/1.1\r\nHost: {host}\r\n".encode("latin-1"))
        slow_header.settimeout(1.0)
        try:
            data = slow_header.recv(1024)
        except (ConnectionResetError, OSError):
            data = b""
        slow_header.close()
        self.assertEqual(data, b"")
        self.assertTrue(server.wait_for_idle(timeout=2.0))

        slow_body = socket.create_connection(("127.0.0.1", server.port), timeout=1.0)
        slow_body.sendall(
            (
                f"GET /api/health HTTP/1.1\r\nHost: {host}\r\n"
                f"Content-Type: application/json\r\nContent-Length: 10\r\n\r\n{{"
            ).encode("latin-1")
        )
        slow_body.settimeout(1.0)
        try:
            data = slow_body.recv(1024)
        except (ConnectionResetError, OSError):
            data = b""
        slow_body.close()
        self.assertEqual(data, b"")
        self.assertTrue(server.wait_for_idle(timeout=2.0))

        healthy = self.request(server, "GET", "/api/health")
        self.assertEqual(healthy.status, 200)

        # Worker/connection cap 64: saturating workers yields structured 503.
        capped = self.start_server(read_timeout=4.0, write_timeout=1.0)
        capped_host = f"127.0.0.1:{capped.port}"
        self.assertEqual(capped.connection_cap, 64)
        sockets: list[socket.socket] = []
        try:
            for _ in range(64):
                s = socket.create_connection(("127.0.0.1", capped.port), timeout=3.0)
                sockets.append(s)
            self.assertTrue(
                wait_until(lambda: capped.active_connections == 64, timeout=4.0),
                f"active={capped.active_connections}",
            )
            overload = parse_raw_response(
                raw_exchange(
                    capped.port,
                    raw_payload("GET", "/api/health", host=capped_host),
                    timeout=3.0,
                )
            )
            self.assertEqual(overload.status, 503)
            self.assert_security_headers(overload)
            self.assertEqual(overload.header("cache-control"), "no-store")
            self.assertIsNone(overload.header("etag"))
            env = self.assert_envelope(overload, ok=False, revision=None)
            self.assertEqual(env["error"]["code"], "service_unavailable")
            self.assertEqual(env["error"]["details"]["reason"], "connection_cap")
            self.assertEqual(env["error"]["details"]["cap"], 64)
            self.assertEqual(capped.active_connections, 64)
        finally:
            for s in sockets:
                s.close()
        self.assertTrue(capped.wait_for_idle(timeout=4.0), f"active={capped.active_connections}")
        self.assertTrue(
            wait_until(
                lambda: not [
                    t for t in threading.enumerate()
                    if t.is_alive() and t.name.startswith("dashboard-http-worker-")
                ],
                timeout=3.0,
            )
        )
        recovered = self.request(capped, "GET", "/api/health")
        self.assertEqual(recovered.status, 200)

    def test_injected_500_and_dashboard_error_envelopes_and_logs_sanitized(self) -> None:
        logs = io.StringIO()
        server = self.start_server(log_stream=logs)
        pid = self.project_id
        temp_state_path = str(self.root / ".autonomous" / "projects" / pid / "state.json")
        token_value = "b" * 64
        token_hash = "a" * 64
        ses_canary = "ses_CANARY_http_secret_123"
        plain_canary = "plain-canary-session-XYZ789"
        source_canary = "plain-canary-source-XYZ790"
        token_path = ".opencode/plugins/.runtime-token"
        injected = RuntimeError(
            f"boom {ses_canary} {plain_canary} {source_canary} {temp_state_path} "
            f"{token_path} plugin_token_sha256={token_hash} token={token_value}\n"
            f'Traceback (most recent call last):\n  File "{temp_state_path}", line 1, in x'
        )
        with mock.patch.object(
            projects_api, "build_projects_response", side_effect=injected
        ):
            response = self.request(server, "GET", "/api/projects")
        self.assertEqual(response.status, 500)
        self.assert_security_headers(response)
        self.assertEqual(response.header("cache-control"), "no-store")
        self.assertIsNone(response.header("etag"))
        env = self.assert_envelope(response, ok=False, revision=None)
        self.assertEqual(env["error"]["code"], "internal_error")
        self.assertEqual(env["error"]["message"], "internal server error")
        forbidden = [
            ses_canary,
            plain_canary,
            source_canary,
            temp_state_path,
            token_path,
            token_hash,
            token_value,
            "Traceback",
            'File "',
            "/home/",
        ]
        self.assert_no_forbidden_text(response.body, forbidden)

        # GET with canary query rejected; logs must strip query and canaries.
        query_canary = self.request(
            server,
            "GET",
            f"/api/health?token={token_value}&session_id={ses_canary}&note={plain_canary}",
        )
        self.assertEqual(query_canary.status, 400)
        self.assertEqual(query_canary.json()["error"]["code"], "invalid_request")
        # Dynamic project id in a matched route is logged as a route template.
        project_canary = self.request(server, "GET", f"/api/projects/{ses_canary}")
        self.assertEqual(project_canary.status, 404)
        # Unmatched path with canaries reduces to safe segments.
        unknown_canary = self.request(
            server,
            "GET",
            f"/api/projects/{plain_canary}/extra?secret={source_canary}",
        )
        self.assertEqual(unknown_canary.status, 404)
        # Path traversal with canary segment is rejected and logged safely.
        traversal_canary = self.request(
            server, "GET", f"/api/projects/{ses_canary}/../{source_canary}"
        )
        self.assertEqual(traversal_canary.status, 400)

        log_text = logs.getvalue()
        self.assert_no_forbidden_text(log_text, forbidden)
        for line in log_text.splitlines():
            self.assertTrue(line.startswith("dashboard: "), line)
            self.assertNotIn("\r", line)
        self.assertIn("GET /api/projects 500", log_text)
        self.assertIn("internal_error", log_text)
        self.assertIn("GET /api/health 400", log_text)
        self.assertIn("GET /api/projects/{projectId} 404", log_text)
        self.assertNotIn("token=", log_text)
        self.assertNotIn("session_id=", log_text)

        # Structured DashboardError envelope preserves code/status/revision and
        # recursively omits sensitive keys while scrubbing text/paths/canaries.
        revision = "sha256:" + "d" * 64
        dashboard_error = DashboardError(
            "corrupt_state",
            f"state corrupt {temp_state_path} {ses_canary} {token_value}",
            status=503,
            revision=revision,
            details={
                "reason": f"bad {temp_state_path} {token_value}",
                "session_id": ses_canary,
                "source_session_id": source_canary,
                "token": token_value,
                "plugin_token_sha256": token_hash,
                "nested": {"note": f"value {plain_canary}"},
            },
        )
        with mock.patch.object(
            projects_api, "build_projects_response", side_effect=dashboard_error
        ):
            error_response = self.request(server, "GET", "/api/projects")
        self.assertEqual(error_response.status, 503)
        self.assert_security_headers(error_response)
        self.assertIsNone(error_response.header("etag"))
        error_env = self.assert_envelope(
            error_response, ok=False, revision=revision
        )
        self.assertEqual(error_env["error"]["code"], "corrupt_state")
        details = error_env["error"]["details"]
        self.assertNotIn("session_id", details)
        self.assertNotIn("source_session_id", details)
        self.assertNotIn("token", details)
        self.assertNotIn("plugin_token_sha256", details)
        self.assert_no_forbidden_text(
            error_response.body,
            [
                ses_canary,
                source_canary,
                plain_canary,
                temp_state_path,
                token_path,
                token_hash,
                token_value,
                "Traceback",
                'File "',
                "/home/",
            ],
        )
        self.assert_no_forbidden_text(
            logs.getvalue(),
            [ses_canary, source_canary, plain_canary, temp_state_path, token_hash, token_value],
        )


class CliLifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="dash-cli-test-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        info = fixtures.build_healthy_root(self.root)
        self.project_id = info.project_id
        (self.root / "dashboard" / "static").mkdir(parents=True, exist_ok=True)
        (self.root / "dashboard" / "static" / "index.html").write_text(
            "<!doctype html><title>cli</title>\n", encoding="utf-8"
        )
        self.static_root = self.root / "dashboard" / "static"
        self.config = DashboardConfig(
            data_root=self.root,
            static_root=self.static_root,
            clock=lambda: FIXED_NOW,
            port=0,
            host="127.0.0.1",
        )

    def _capture(self) -> tuple[io.StringIO, io.StringIO]:
        return io.StringIO(), io.StringIO()

    def test_non_loopback_host_and_invalid_port_refused(self) -> None:
        cases = [
            (["--port", "8787", "--host", "0.0.0.0"], "non-loopback"),
            (["--port", "8787", "--host", "192.168.1.10"], "non-loopback"),
            (["--port", "8787", "--host", "localhost"], "non-loopback"),
            (["--port", "70000"], "port"),
            (["--port", "-1"], "port"),
        ]
        for argv, expected in cases:
            with self.subTest(argv=argv):
                out, err = self._capture()
                with mock.patch.object(sys, "stdout", out), mock.patch.object(
                    sys, "stderr", err
                ):
                    code = server_module.main(argv, install_signals=False)
                self.assertNotEqual(code, 0)
                self.assertEqual(out.getvalue(), "")
                err_text = err.getvalue()
                self.assertIn(expected, err_text.lower())
                self.assertNotIn("Traceback", err_text)
                self.assertNotIn("File \"", err_text)

        with mock.patch.object(server_module, "run_server") as run_mock:
            run_mock.return_value = 0
            out, err = self._capture()
            with mock.patch.object(sys, "stdout", out), mock.patch.object(
                sys, "stderr", err
            ):
                code = server_module.main(["--port", "0", "--host", "::1"], install_signals=False)
            self.assertEqual(code, 0)
            run_mock.assert_called_once()
            cfg = run_mock.call_args.args[0]
            self.assertEqual(cfg.host, "::1")
            self.assertEqual(cfg.data_root, config_module.DEFAULT_DATA_ROOT)
            self.assertEqual(cfg.static_root, config_module.DEFAULT_STATIC_ROOT)

    def test_busy_port_reports_sanitized_error(self) -> None:
        blocker = server_module.create_server(
            DashboardConfig(
                data_root=self.root,
                static_root=self.root / "dashboard" / "static",
                clock=lambda: FIXED_NOW,
                port=0,
                host="127.0.0.1",
            )
        )
        try:
            busy_port = blocker.port
            with self.assertRaises(OSError):
                server_module.create_server(
                    DashboardConfig(
                        data_root=self.root,
                        static_root=self.root / "dashboard" / "static",
                        clock=lambda: FIXED_NOW,
                        port=busy_port,
                        host="127.0.0.1",
                    )
                )
            # start_server translates EADDRINUSE into the sanitized CLI error.
            with self.assertRaises(server_module.PortInUseError):
                server_module.start_server(
                    DashboardConfig(
                        data_root=self.root,
                        static_root=self.root / "dashboard" / "static",
                        clock=lambda: FIXED_NOW,
                        port=busy_port,
                        host="127.0.0.1",
                    )
                )
            out, err = self._capture()
            with mock.patch.object(sys, "stdout", out), mock.patch.object(
                sys, "stderr", err
            ):
                # Use main with the busy port; default root is not read before bind fails.
                code = server_module.main(
                    ["--port", str(busy_port)], install_signals=False
                )
            self.assertEqual(code, 1)
            self.assertIn("in use", err.getvalue().lower())
            self.assertIn(str(busy_port), err.getvalue())
            self.assertNotIn("Traceback", err.getvalue())
            self.assertNotIn("File \"", err.getvalue())
        finally:
            blocker.server_close()

    def test_graceful_shutdown_helper_and_signal_handler(self) -> None:
        stop = threading.Event()
        seen: dict[str, Any] = {}

        def ready(url: str, srv: Any) -> None:
            seen["url"] = url
            seen["port"] = srv.port
            seen["active_before"] = srv.active_connections

        def stopper() -> None:
            # Brief delay ensures serve_forever is running before shutdown.
            time.sleep(0.05)
            seen["health"] = None
            try:
                conn = http.client.HTTPConnection("127.0.0.1", seen["port"], timeout=2)
                conn.request("GET", "/api/health")
                resp = conn.getresponse()
                resp.read()
                seen["health"] = resp.status
                conn.close()
            except Exception as exc:  # pragma: no cover - diagnostic only
                seen["health"] = exc
            stop.set()

        thread_ready = threading.Event()

        def ready_wrapper(url: str, srv: Any) -> None:
            ready(url, srv)
            timer = threading.Thread(target=stopper, daemon=True)
            timer.start()
            thread_ready.set()

        out, err = self._capture()
        code = server_module.run_server(
            self.config,
            ready_callback=ready_wrapper,
            stop_event=stop,
            install_signals=False,
            out=out,
            err=err,
        )
        self.assertEqual(code, 0)
        self.assertTrue(thread_ready.is_set())
        self.assertEqual(seen["health"], 200)
        self.assertTrue(seen["url"].startswith("http://127.0.0.1:"))
        self.assertIn("dashboard listening on http://127.0.0.1:", out.getvalue())
        # Listener is closed after clean shutdown.
        with self.assertRaises(OSError):
            probe = socket.create_connection(("127.0.0.1", seen["port"]), timeout=0.5)
            probe.close()

        # Signal handlers set the stop event and restore cleanly.
        event = threading.Event()
        restore = server_module.install_signal_handlers(event)
        self.assertIsNotNone(restore)
        handler = None
        for sig in (server_module.signal.SIGINT, server_module.signal.SIGTERM):
            current = server_module.signal.getsignal(sig)
            if callable(current):
                handler = current
                break
        self.assertIsNotNone(handler)
        assert handler is not None
        handler(server_module.signal.SIGTERM, None)
        self.assertTrue(event.is_set())
        assert restore is not None
        restore()

    def test_no_project_flag_and_config_defaults(self) -> None:
        parser = server_module.build_parser()
        with self.assertRaises(SystemExit):
            parser.parse_args(["--project", "demo"])
        with self.assertRaises(ValueError):
            server_module.build_config(port=0, host="0.0.0.0")
        with self.assertRaises(ValueError):
            server_module.build_config(port=70000, host="127.0.0.1")
        default = server_module.build_config()
        self.assertEqual(default.host, config_module.DEFAULT_HOST)
        self.assertEqual(default.port, config_module.DEFAULT_PORT)
        self.assertEqual(default.data_root, config_module.DEFAULT_DATA_ROOT)
        self.assertEqual(default.static_root, config_module.DEFAULT_STATIC_ROOT)
        self.assertTrue(default.data_root.is_absolute())
        self.assertEqual(default.static_root, default.data_root / "dashboard" / "static")


if __name__ == "__main__":
    unittest.main()
