"""Phase 2 read-only, lock, snapshot, slow-client and cap integration tests (T-020).

These tests exercise a real loopback server created through
``dashboard.http.create_server`` with injected temporary ``data_root`` and
``static_root`` fixtures.  The repository's real ``.autonomous`` state and
token are never touched.

Coverage:
* Absent and non-writable (mode 0444) ``.autonomous/.lock`` health requests
  return structured degraded ``503 lock_unavailable`` with zero subprocess
  spawns and zero file creation/modification (spy/mock + before/after
  file-set/hash snapshots).
* Pre-existing regular lock: all read routes, SSE and health succeed and a
  complete before/after file-set+hash snapshot is unchanged.
* Full read-route/SSE/health snapshots with pre-existing, absent and 0444
  locks: no lock creation/modification, no ``__pycache__``/temp files, no
  state changes.
* Route allowlist/read-only boundary, mutating method 405s, no control
  routes, no production file writes and no mutating orchctl reachability.
* Cross-project isolation, symlinked project/state/document/static rejection
  and traversal/encoded/NUL/backslash/duplicate-slash rejection.
* Slow-header, slow-body, idle and non-reading SSE clients time out/evict
  within configured short bounds, worker/poller threads return to baseline and
  other requests continue succeeding.
* Connection/worker cap saturation returns structured 503 without thread
  leaks; Host/Origin/CSP and security headers hold on read routes.
"""
from __future__ import annotations

import ast
import atexit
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
import unittest
from datetime import datetime, timezone
from pathlib import Path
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
REPO_ROOT = Path(__file__).resolve().parents[2]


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

from dashboard import (  # noqa: E402
    http as http_module,
    orchctl_adapter,
    routes as routes_module,
    sse,
)
from dashboard.config import (  # noqa: E402
    CONTENT_SECURITY_POLICY,
    PHASE2_ROUTE_PATTERNS,
    SECURITY_HEADERS,
    DashboardConfig,
)
from dashboard.tests import fixtures  # noqa: E402

FIXED_NOW = datetime(2026, 12, 30, 12, 5, 0, tzinfo=timezone.utc)
STATIC_FILES = {
    "index.html": (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<title>Read-only fixture</title></head><body><main><h1>Read-only</h1>"
        "</main></body></html>\n"
    ),
    "assets/app.css": "body{margin:0}\n",
    "assets/module.mjs": "export const value = 7;\n",
}


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def fingerprint_tree(root: Path) -> dict[str, tuple[Any, ...]]:
    """Content+metadata snapshot for isolated temporary roots only.

    Refuses any root equal to, under, or containing the real repository root so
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


def wait_until(predicate: Any, timeout: float = 3.0, interval: float = 0.01) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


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
        headers[key] = headers[key] + ", " + value if key in headers else value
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
) -> bytes:
    lines = [f"{method} {target} HTTP/1.1"]
    if host is not None:
        lines.append(f"Host: {host}")
    if origin is not None:
        lines.append(f"Origin: {origin}")
    items = headers.items() if isinstance(headers, dict) else (headers or [])
    for name, value in items:
        lines.append(f"{name}: {value}")
    if body:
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
    if status == 200:
        while b"\n\n" not in rest:
            chunk = sock.recv(4096)
            if not chunk:
                break
            rest += chunk
    return sock, status, headers, rest


def parse_sse_frame(frame: bytes) -> dict[str, Any]:
    assert frame.endswith(b"\n\n"), repr(frame)
    assert b"\r" not in frame, repr(frame)
    parsed: dict[str, Any] = {"comments": []}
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


def stop_server(server: Any, thread: threading.Thread) -> None:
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


class ReadOnlyTestBase(unittest.TestCase):
    maxDiff = None

    def make_temp_dir(self, prefix: str = "phase2-ro-") -> Path:
        td = tempfile.TemporaryDirectory(prefix=prefix)
        self.addCleanup(td.cleanup)
        return Path(td.name)

    def guard_repository_writes(self) -> RepositoryWriteGuard:
        """Activate the in-process repository write guard for this test.

        Temp-root writes stay allowed; any write-capable operation targeting
        the real repository root outside temp roots is rejected and recorded.
        The guard deactivates via unittest cleanup (finally semantics) after
        server shutdown cleanups, and zero violations are asserted first.
        """
        guard = self.enterContext(RepositoryWriteGuard())
        self.addCleanup(self._assert_no_guard_violations, guard)
        return guard

    @staticmethod
    def _assert_no_guard_violations(guard: RepositoryWriteGuard) -> None:
        violations = guard.violations
        if violations:
            raise AssertionError(f"real repository writes detected: {violations!r}")

    def make_static_root_in(self, root: Path) -> Path:
        static_root = root / "dashboard" / "static"
        for rel, content in STATIC_FILES.items():
            path = static_root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        return static_root

    def start_server(
        self,
        *,
        data_root: Path,
        static_root: Path | None = None,
        log_stream: io.StringIO | None = None,
        **kwargs: Any,
    ) -> http_module.DashboardHTTPServer:
        static = static_root if static_root is not None else self.make_static_root_in(data_root)
        config = DashboardConfig(
            data_root=data_root,
            static_root=static,
            clock=lambda: FIXED_NOW,
            port=0,
            host="127.0.0.1",
        )
        kwargs.setdefault("read_timeout", 2.0)
        kwargs.setdefault("write_timeout", 2.0)
        if log_stream is not None:
            kwargs["log_stream"] = log_stream
        elif "log_stream" not in kwargs:
            kwargs["log_stream"] = io.StringIO()
        server = http_module.create_server(config, **kwargs)
        thread = threading.Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.02},
            name=f"phase2-readonly-serve-{id(server)}",
            daemon=True,
        )
        thread.start()
        self.addCleanup(stop_server, server, thread)
        return server

    def request(
        self,
        server: Any,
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
                header_map[key] = (
                    header_map[key] + ", " + value if key in header_map else value
                )
            return Response(resp.status, header_map, data)
        finally:
            conn.close()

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
        cors = [name for name in response.headers if name.startswith("access-control-")]
        self.assertEqual(cors, [], msg="CORS headers must never be emitted")

    def assert_envelope(self, response: Response, *, ok: bool) -> dict[str, Any]:
        self.assertEqual(response.header("content-type"), http_module.HTTP_JSON_CONTENT_TYPE)
        data = response.json()
        self.assertEqual(set(data.keys()), {"ok", "data", "error", "generated_at", "revision"})
        self.assertIs(data["ok"], ok)
        if ok:
            self.assertIsNone(data["error"])
        else:
            self.assertIsNone(data["data"])
            self.assertIsInstance(data["error"], dict)
            self.assertTrue(data["error"].get("code"))
            self.assertTrue(data["error"].get("message"))
        return data

    def assert_no_forbidden_text(self, payload: bytes | str, values: list[str]) -> None:
        text = payload.decode("utf-8", "replace") if isinstance(payload, bytes) else payload
        for value in values:
            self.assertNotIn(value, text, msg=f"forbidden value leaked: {value!r}")

    def assert_json_error(self, response: Response, status: int, code: str) -> dict[str, Any]:
        self.assertEqual(response.status, status)
        self.assert_security_headers(response)
        self.assertEqual(response.header("cache-control"), "no-store")
        self.assertIsNone(response.header("etag"))
        env = self.assert_envelope(response, ok=False)
        self.assertEqual(env["error"]["code"], code)
        return env

    def exercise_all_read_routes(
        self,
        server: Any,
        project_id: str,
        *,
        lock_available: bool,
    ) -> None:
        """Issue every Phase 2 read route (GET/HEAD/static/SSE) with checks."""
        engine_routes = (
            f"/api/projects/{project_id}",
            f"/api/projects/{project_id}/health",
            f"/api/projects/{project_id}/model-lock",
        )
        read_routes = (
            "/api/health",
            "/api/projects",
            f"/api/projects/{project_id}/agents",
            f"/api/projects/{project_id}/delegations",
            f"/api/projects/{project_id}/activity?limit=5",
            f"/api/projects/{project_id}/documents",
            f"/api/projects/{project_id}/documents/IDEA.md",
        )
        for path in read_routes:
            for method in ("GET", "HEAD"):
                with self.subTest(route=path, method=method):
                    response = self.request(server, method, path)
                    self.assertEqual(response.status, 200, msg=f"{method} {path}")
                    self.assert_security_headers(response)
                    self.assertEqual(response.header("cache-control"), "no-store")
                    if method == "HEAD":
                        self.assertEqual(response.body, b"")
                    else:
                        self.assert_envelope(response, ok=True)
        for path in engine_routes:
            for method in ("GET", "HEAD"):
                with self.subTest(route=path, method=method, lock=lock_available):
                    response = self.request(server, method, path)
                    if lock_available:
                        self.assertEqual(response.status, 200)
                        self.assert_security_headers(response)
                        if method == "GET":
                            self.assert_envelope(response, ok=True)
                    else:
                        self.assertEqual(response.status, 503)
                        self.assert_security_headers(response)
                        if method == "GET":
                            env = self.assert_envelope(response, ok=False)
                            self.assertEqual(env["error"]["code"], "lock_unavailable")
                    self.assertEqual(response.header("cache-control"), "no-store")
        for path, content_type in (
            ("/", "text/html; charset=utf-8"),
            ("/static/assets/app.css", "text/css; charset=utf-8"),
            ("/static/assets/module.mjs", "text/javascript; charset=utf-8"),
        ):
            for method in ("GET", "HEAD"):
                with self.subTest(static=path, method=method):
                    response = self.request(server, method, path)
                    self.assertEqual(response.status, 200)
                    self.assert_security_headers(response)
                    self.assertEqual(response.header("content-type"), content_type)
                    self.assertEqual(response.header("cache-control"), "public, max-age=60")
                    if method == "HEAD":
                        self.assertEqual(response.body, b"")
        # SSE GET connects, emits connected, and cleans up on close.
        host = f"127.0.0.1:{server.port}"
        sock, status, headers, rest = open_sse_socket(
            server.port,
            raw_payload("GET", f"/api/projects/{project_id}/events", host=host),
        )
        try:
            self.assertEqual(status, 200)
            self.assert_security_headers(Response(status, headers, rest))
            self.assertEqual(
                headers.get("cache-control"), "no-store"
            )
            self.assertIsNone(headers.get("etag"))
            frame_end = rest.find(b"\n\n")
            self.assertNotEqual(frame_end, -1)
            frame = parse_sse_frame(rest[: frame_end + 2])
            self.assertEqual(frame.get("event"), "connected")
        finally:
            sock.close()
        self.assertTrue(
            wait_until(lambda: server.broker.connection_count(project_id) == 0, timeout=4.0)
        )
        self.assertTrue(wait_until(lambda: server.broker.poller_count() == 0, timeout=4.0))
        self.assertTrue(server.wait_for_idle(timeout=4.0))
        # HEAD /events returns SSE headers with an empty body and no subscription.
        head_events = self.request(server, "HEAD", f"/api/projects/{project_id}/events")
        self.assertEqual(head_events.status, 200)
        self.assertEqual(head_events.body, b"")
        self.assertEqual(
            head_events.header("content-type"), "text/event-stream; charset=utf-8"
        )
        self.assertEqual(head_events.header("cache-control"), "no-store")
        self.assertEqual(server.broker.connection_count(project_id), 0)


# --------------------------------------------------------------------------- lock + snapshots


class LockReadOnlyTests(ReadOnlyTestBase):
    def test_absent_and_0444_lock_health_degraded_zero_spawn_no_writes(self) -> None:
        self.guard_repository_writes()
        cases = (
            ("lock-absent", "lock_missing"),
            ("lock-readonly", "lock_not_writable"),
        )
        for variant, expected_reason in cases:
            with self.subTest(variant=variant):
                root = self.make_temp_dir(f"phase2-ro-{variant}-")
                info = fixtures.build_variant_root(root, variant)
                static_root = self.make_static_root_in(root)
                lock_path = root / ".autonomous" / ".lock"
                before = fingerprint_tree(root)
                before_lock_stat = os.lstat(lock_path) if lock_path.exists() else None
                logs = io.StringIO()
                server = self.start_server(
                    data_root=root, static_root=static_root, log_stream=logs
                )
                with mock.patch(
                    "subprocess.Popen", side_effect=AssertionError("engine spawned")
                ):
                    health = self.request(
                        server, "GET", f"/api/projects/{info.project_id}/health"
                    )
                    detail = self.request(
                        server, "GET", f"/api/projects/{info.project_id}"
                    )
                    model_lock = self.request(
                        server, "GET", f"/api/projects/{info.project_id}/model-lock"
                    )
                for response, path in (
                    (health, f"/api/projects/{info.project_id}/health"),
                    (detail, f"/api/projects/{info.project_id}"),
                    (model_lock, f"/api/projects/{info.project_id}/model-lock"),
                ):
                    env = self.assert_json_error(
                        response, 503, "lock_unavailable"
                    )
                    self.assertEqual(env["error"]["details"]["reason"], expected_reason)
                    forbidden = [
                        str(root),
                        "Traceback",
                        "Permission denied",
                        "plugin_token_sha256",
                        ".runtime-token",
                    ]
                    self.assert_no_forbidden_text(response.body, forbidden)
                self.assertEqual(server.adapter.spawn_count, 0)
                health_env = health.json()
                self.assertEqual(
                    set(health_env["error"]["details"].keys()),
                    {"reason", "cache_ttl_seconds", "debounce_seconds"},
                )
                after = fingerprint_tree(root)
                self.assertEqual(before, after)
                if variant == "lock-absent":
                    self.assertFalse(lock_path.exists())
                    self.assertFalse(lock_path.is_symlink())
                else:
                    self.assertTrue(lock_path.is_file())
                    self.assertEqual(stat.S_IMODE(os.lstat(lock_path).st_mode), 0o444)
                    self.assertEqual(os.lstat(lock_path).st_mtime_ns, before_lock_stat.st_mtime_ns)
                self.assertTrue(
                    wait_until(lambda: logs.getvalue().strip() != "", timeout=2.0)
                )
                log_text = logs.getvalue()
                self.assertNotIn(str(root), log_text)
                self.assertNotIn("Traceback", log_text)
                self.assertNotIn("Permission denied", log_text)
                self.assertNotIn("spawned", log_text)
                self.assertTrue(
                    all(line.startswith("dashboard: ") for line in log_text.splitlines())
                )

    def test_preexisting_lock_readonly_snapshot_all_routes_and_health_ok(self) -> None:
        self.guard_repository_writes()
        root = self.make_temp_dir("phase2-ro-healthy-")
        info = fixtures.build_healthy_root(
            root, task_count=3, wave_count=1, event_count=5
        )
        static_root = self.make_static_root_in(root)
        lock_path = root / ".autonomous" / ".lock"
        self.assertTrue(lock_path.is_file())
        before = fingerprint_tree(root)
        logs = io.StringIO()
        server = self.start_server(data_root=root, static_root=static_root, log_stream=logs)
        self.exercise_all_read_routes(server, info.project_id, lock_available=True)
        self.assertEqual(self.request(server, "GET", "/api/health").status, 200)
        health = self.request(server, "GET", f"/api/projects/{info.project_id}/health")
        self.assertEqual(health.status, 200)
        self.assert_security_headers(health)
        self.assert_envelope(health, ok=True)
        self.assertGreaterEqual(server.adapter.spawn_count, 3)
        after = fingerprint_tree(root)
        self.assertEqual(before, after)
        self.assertFalse(any("__pycache__" in rel or rel.endswith(".pyc") for rel in after))
        self.assertTrue(lock_path.is_file())
        self.assertNotIn(str(root), logs.getvalue())
        self.assertNotIn("Traceback", logs.getvalue())

    def test_readonly_snapshot_all_read_routes_with_absent_and_0444_lock(self) -> None:
        self.guard_repository_writes()
        for variant in ("lock-absent", "lock-readonly"):
            with self.subTest(variant=variant):
                root = self.make_temp_dir(f"phase2-ro-snap-{variant}-")
                info = fixtures.build_variant_root(root, variant)
                static_root = self.make_static_root_in(root)
                lock_path = root / ".autonomous" / ".lock"
                before = fingerprint_tree(root)
                before_lock_stat = os.lstat(lock_path) if lock_path.exists() else None
                before_lock_bytes = lock_path.read_bytes() if lock_path.exists() else None
                logs = io.StringIO()
                server = self.start_server(
                    data_root=root, static_root=static_root, log_stream=logs
                )
                with mock.patch(
                    "subprocess.Popen", side_effect=AssertionError("engine spawned")
                ):
                    self.exercise_all_read_routes(
                        server, info.project_id, lock_available=False
                    )
                self.assertEqual(server.adapter.spawn_count, 0)
                after = fingerprint_tree(root)
                self.assertEqual(before, after)
                self.assertEqual(before.keys(), after.keys())
                self.assertFalse(
                    any("__pycache__" in rel or rel.endswith(".pyc") for rel in after)
                )
                if variant == "lock-absent":
                    self.assertFalse(lock_path.exists())
                    self.assertFalse(lock_path.is_symlink())
                else:
                    self.assertEqual(stat.S_IMODE(os.lstat(lock_path).st_mode), 0o444)
                    self.assertEqual(os.lstat(lock_path).st_mtime_ns, before_lock_stat.st_mtime_ns)
                    self.assertEqual(lock_path.read_bytes(), before_lock_bytes)
                self.assertTrue(
                    wait_until(lambda: logs.getvalue().count("dashboard: ") >= 1, timeout=2.0)
                )
                self.assertNotIn(str(root), logs.getvalue())
                self.assertNotIn("Traceback", logs.getvalue())
                self.assertIn("503", logs.getvalue())


# --------------------------------------------------------------------------- boundary / allowlist


class ReadOnlyBoundaryTests(ReadOnlyTestBase):
    def test_repository_write_guard_blocks_before_creating_or_modifying_files(self) -> None:
        token = f"{os.getpid()}-{time.time_ns()}"
        target = REPO_ROOT / f".write-guard-readonly-selftest-{token}.tmp"
        existing = REPO_ROOT / "dashboard" / "config.py"
        self.assertFalse(target.exists())
        before = existing.read_bytes()
        self.addCleanup(target.unlink, missing_ok=True)
        with RepositoryWriteGuard() as guard:
            with self.assertRaises(RepositoryWriteBlocked):
                target.write_text("blocked", encoding="utf-8")
            self.assertFalse(target.exists())
            with self.assertRaises(RepositoryWriteBlocked):
                with open(existing, "a", encoding="utf-8"):
                    pass
            self.assertEqual(existing.read_bytes(), before)
        self.assertIn(str(target), [path for _op, path in guard.violations])
        self.assertFalse(target.exists())

    def test_fingerprint_tree_refuses_repository_root_and_allows_temp_root(self) -> None:
        for refused in (REPO_ROOT, REPO_ROOT / "dashboard"):
            with self.assertRaises(AssertionError):
                fingerprint_tree(refused)
        root = self.make_temp_dir("phase2-ro-fp-")
        (root / "file.txt").write_text("ok", encoding="utf-8")
        self.assertEqual(fingerprint_tree(root), fingerprint_tree(root))

    def test_route_allowlist_mutating_methods_404_controls_and_no_writes(self) -> None:
        self.guard_repository_writes()
        root = self.make_temp_dir("phase2-ro-routes-")
        info = fixtures.build_healthy_root(
            root, task_count=3, wave_count=1, event_count=5
        )
        static_root = self.make_static_root_in(root)
        server = self.start_server(data_root=root, static_root=static_root)
        pid = info.project_id
        host = f"127.0.0.1:{server.port}"

        phase2_specs = tuple(
            spec for spec in server.registry.specs if spec.phase == "phase2"
        )
        self.assertEqual(
            tuple(spec.pattern for spec in phase2_specs), tuple(PHASE2_ROUTE_PATTERNS)
        )
        for spec in phase2_specs:
            self.assertEqual(spec.methods, ("GET", "HEAD"))
            self.assertIn(spec.kind, {"json", "static", "sse"})
            self.assertTrue(callable(spec.handler))
            if spec.pattern == "/api/projects/{projectId}/activity":
                self.assertEqual(spec.query_params, ("limit", "before", "type"))
            else:
                self.assertEqual(spec.query_params, ())
            for token in (
                "approve",
                "retry",
                "start",
                "stop",
                "delete",
                "mutate",
                "write",
                "action",
                "control",
            ):
                self.assertNotIn(token, spec.pattern.lower())

        # Static scan: production dashboard modules perform no file writes and
        # no module other than the orchctl adapter imports subprocess.
        dashboard_dir = Path(__file__).resolve().parents[1]
        write_attrs = {
            "write_text",
            "write_bytes",
            "mkdir",
            "makedirs",
            "unlink",
            "rmdir",
            "rename",
            "rmtree",
            "remove",
            "chmod",
        }
        for module_path in sorted(dashboard_dir.glob("*.py")):
            source = module_path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(module_path))
            imported: set[str] = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported.update(alias.name.split(".")[0] for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imported.add(node.module.split(".")[0])
                if isinstance(node, ast.Call):
                    attr = getattr(node.func, "attr", "")
                    if attr in write_attrs:
                        self.fail(
                            f"{module_path.name}:{node.lineno}: forbidden write call .{attr}"
                        )
                    if isinstance(node.func, ast.Name) and node.func.id in {
                        "open",
                        "compile",
                        "exec",
                        "eval",
                    }:
                        self.fail(
                            f"{module_path.name}:{node.lineno}: forbidden call {node.func.id}"
                        )
            if module_path.name != "orchctl_adapter.py":
                self.assertNotIn("subprocess", imported, module_path.name)

        # The only orchctl subcommands reachable from the adapter are read-only.
        self.assertEqual(
            orchctl_adapter.ORCHCTL_READONLY_SUBCOMMANDS,
            ("validate", "recover", "status"),
        )
        for subcommand in (
            "init",
            "task-assign",
            "task-result",
            "wave-start",
            "wave-accept",
            "plan-approve",
            "project-accept",
            "reject",
            "review-add",
            "finding-resolve",
            "replan",
            "model-migrate",
            "model-violation-resolve",
            "approval-request",
            "approval-grant",
            "unblock",
        ):
            with self.subTest(subcommand=subcommand):
                with self.assertRaises(ValueError):
                    orchctl_adapter.build_orchctl_argv(pid, subcommand)

        # Control-like endpoints are not registered (404) and leak nothing.
        for path in (
            f"/api/projects/{pid}/approve",
            f"/api/projects/{pid}/retry",
            f"/api/projects/{pid}/start",
            f"/api/projects/{pid}/stop",
            "/api/control",
            "/api/start",
            "/state.json",
        ):
            with self.subTest(control_path=path):
                response = self.request(server, "GET", path)
                self.assert_json_error(response, 404, "not_found")
                self.assert_no_forbidden_text(
                    response.body, [str(root), "Traceback", "plugin_token_sha256"]
                )

        # Raw state is never served via documents.
        raw_state = self.request(
            server, "GET", f"/api/projects/{pid}/documents/state.json"
        )
        self.assert_json_error(raw_state, 400, "document_not_allowed")
        self.assertNotIn(b"schema_version", raw_state.body)

        # Mutating methods return 405 on every read route/static path.
        state_path = root / ".autonomous" / "projects" / pid / "state.json"
        before_state = state_path.read_bytes()
        route_paths = [
            "/api/health",
            "/api/projects",
            f"/api/projects/{pid}",
            f"/api/projects/{pid}/health",
            f"/api/projects/{pid}/model-lock",
            f"/api/projects/{pid}/agents",
            f"/api/projects/{pid}/delegations",
            f"/api/projects/{pid}/activity",
            f"/api/projects/{pid}/documents",
            f"/api/projects/{pid}/documents/IDEA.md",
            f"/api/projects/{pid}/events",
            "/",
            "/static/assets/app.css",
            "/unknown/path",
        ]
        for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "CONNECT"):
            for path in route_paths:
                with self.subTest(method=method, path=path):
                    response = parse_raw_response(
                        raw_exchange(server.port, raw_payload(method, path, host=host))
                    )
                    self.assertEqual(response.status, 405)
                    self.assertEqual(response.header("allow"), "GET, HEAD")
                    self.assert_security_headers(response)
                    env = self.assert_envelope(response, ok=False)
                    self.assertEqual(env["error"]["code"], "method_not_allowed")
        self.assertEqual(state_path.read_bytes(), before_state)

    def test_cross_project_symlink_and_traversal_rejection(self) -> None:
        self.guard_repository_writes()
        root = self.make_temp_dir("phase2-ro-fs-")
        info_alpha = fixtures.build_healthy_root(
            root, "alpha-project", task_count=3, wave_count=1, event_count=5
        )
        engine = fixtures.EngineInfo(
            root=root,
            token=info_alpha.token,
            token_sha256=info_alpha.token_sha256,
            plugin_sha256=info_alpha.plugin_sha256,
            agent_count=29,
        )
        info_beta = fixtures.add_project(
            root, "beta-project", task_count=3, wave_count=1, event_count=5, engine=engine
        )
        beta_state = read_json(info_beta.state_path)
        beta_state["idea"] = "BETA-ONLY-CANARY idea"
        write_json(info_beta.state_path, beta_state)
        (info_beta.project_dir / "IDEA.md").write_text(
            "# Beta\n\nBETA-ONLY-CANARY document\n", encoding="utf-8"
        )
        # Symlinked project directory, state file and document.
        outside_project = root / "outside-linked-project"
        outside_project.mkdir()
        write_json(
            outside_project / "state.json",
            {
                "schema_version": 1,
                "project_id": "linked-project",
                "stage": "EXECUTION",
                "tasks": {},
                "waves": {},
                "history": [],
                "reviews": [],
            },
        )
        (outside_project / "IDEA.md").write_text(
            "# Outside\n\nOUTSIDE-PROJECT-CANARY\n", encoding="utf-8"
        )
        (root / ".autonomous/projects/linked-project").symlink_to(
            outside_project, target_is_directory=True
        )
        sym_state = fixtures.add_project(
            root,
            "symlink-state",
            task_count=3,
            wave_count=1,
            event_count=5,
            engine=engine,
        )
        outside_state = root / "outside-state.json"
        outside_state.write_bytes(sym_state.state_path.read_bytes())
        sym_state.state_path.unlink()
        sym_state.state_path.symlink_to(outside_state)
        sym_doc = fixtures.add_project(
            root,
            "symlink-doc",
            task_count=3,
            wave_count=1,
            event_count=5,
            engine=engine,
        )
        outside_doc = root / "outside-IDEA.md"
        outside_doc.write_text("# Outside doc\n\nOUTSIDE-DOC-CANARY\n", encoding="utf-8")
        (sym_doc.project_dir / "IDEA.md").unlink()
        (sym_doc.project_dir / "IDEA.md").symlink_to(outside_doc)
        static_root = self.make_static_root_in(root)
        outside_static = root / "outside-static.css"
        outside_static.write_text("/* OUTSIDE-STATIC-CANARY */\n", encoding="utf-8")
        (static_root / "evil.css").symlink_to(outside_static)

        before = fingerprint_tree(root)
        server = self.start_server(data_root=root, static_root=static_root)
        host = f"127.0.0.1:{server.port}"
        forbidden = [
            "BETA-ONLY-CANARY",
            "OUTSIDE-PROJECT-CANARY",
            "OUTSIDE-DOC-CANARY",
            "OUTSIDE-STATIC-CANARY",
            str(root),
            "Traceback",
        ]

        # Cross-project: alpha routes/SSE never expose beta's canary/content.
        for path in (
            "/api/projects/alpha-project",
            "/api/projects/alpha-project/health",
            "/api/projects/alpha-project/model-lock",
            "/api/projects/alpha-project/agents",
            "/api/projects/alpha-project/delegations",
            "/api/projects/alpha-project/activity?limit=500",
            "/api/projects/alpha-project/documents",
            "/api/projects/alpha-project/documents/IDEA.md",
        ):
            with self.subTest(cross_project=path):
                response = self.request(server, "GET", path)
                self.assertEqual(response.status, 200)
                self.assert_no_forbidden_text(
                    response.body, ["BETA-ONLY-CANARY", "beta-project"]
                )
        sock, status, headers, rest = open_sse_socket(
            server.port,
            raw_payload("GET", "/api/projects/alpha-project/events", host=host),
        )
        try:
            self.assertEqual(status, 200)
            self.assert_no_forbidden_text(rest, ["BETA-ONLY-CANARY", "beta-project"])
        finally:
            sock.close()
        self.assertTrue(
            wait_until(lambda: server.broker.connection_count("alpha-project") == 0, timeout=4.0)
        )
        self.assertTrue(wait_until(lambda: server.broker.poller_count() == 0, timeout=4.0))
        self.assertTrue(server.wait_for_idle(timeout=4.0))

        # Traversal/encoded/NUL/backslash/duplicate-slash/absolute rejections.
        cases = [
            ("/api/projects/../beta-project", "path_traversal"),
            ("/api/projects/%2e%2e/beta-project", "encoded_path"),
            ("/api/projects/alpha-project/documents/..%2f..%2fstate.json", "encoded_path"),
            ("/api/projects/alpha-project/documents/%2e%2e/state.json", "encoded_path"),
            ("/api/projects/alpha-project/documents/TASKS\\T-001.md", "backslash_path"),
            ("/api/projects/alpha-project/documents/TASKS//T-001.md", "duplicate_slash"),
            ("/api/projects//alpha-project/activity", "duplicate_slash"),
            ("/api/projects/alpha-project/documents/state.json", "document_not_allowed"),
            ("/static/../index.html", "path_traversal"),
            ("/static/%2e%2e/index.html", "encoded_path"),
            ("/static/a\\b.css", "backslash_path"),
            ("/static//index.html", "duplicate_slash"),
            ("/api/projects/%00", "encoded_path"),
        ]
        for target, expected_code in cases:
            with self.subTest(target=target):
                response = parse_raw_response(
                    raw_exchange(
                        server.port,
                        f"GET {target} HTTP/1.1\r\nHost: {host}\r\n\r\n".encode("latin-1"),
                    )
                )
                self.assert_json_error(response, 400, expected_code)
                self.assert_no_forbidden_text(response.body, forbidden)
        nul_resp = parse_raw_response(
            raw_exchange(
                server.port,
                b"GET /api/health\x00 HTTP/1.1\r\nHost: "
                + host.encode("latin-1")
                + b"\r\n\r\n",
            )
        )
        self.assert_json_error(nul_resp, 400, "nul_byte")
        absolute = parse_raw_response(
            raw_exchange(
                server.port,
                f"GET /etc/passwd HTTP/1.1\r\nHost: {host}\r\n\r\n".encode("latin-1"),
            )
        )
        self.assertEqual(absolute.status, 404)
        self.assert_no_forbidden_text(absolute.body, forbidden)

        # Symlinked project/state/document/static rejection.
        listing = self.request(server, "GET", "/api/projects")
        self.assertEqual(listing.status, 200)
        ids = [entry["project_id"] for entry in listing.json()["data"]["projects"]]
        self.assertNotIn("linked-project", ids)
        by_id = {e["project_id"]: e for e in listing.json()["data"]["projects"]}
        self.assertEqual(by_id["symlink-state"]["error_code"], "symlink_rejected")
        for path in (
            "/api/projects/linked-project",
            "/api/projects/linked-project/health",
            "/api/projects/linked-project/model-lock",
            "/api/projects/linked-project/agents",
            "/api/projects/linked-project/delegations",
            "/api/projects/linked-project/activity",
            "/api/projects/linked-project/documents",
            "/api/projects/linked-project/documents/IDEA.md",
        ):
            with self.subTest(symlink_project=path):
                response = self.request(server, "GET", path)
                self.assert_json_error(response, 404, "project_not_found")
                self.assert_no_forbidden_text(response.body, forbidden)
        linked_events = parse_raw_response(
            raw_exchange(
                server.port,
                raw_payload("GET", "/api/projects/linked-project/events", host=host),
            )
        )
        self.assert_json_error(linked_events, 404, "project_not_found")
        for path in (
            "/api/projects/symlink-state",
            "/api/projects/symlink-state/activity",
            "/api/projects/symlink-state/documents",
        ):
            with self.subTest(symlink_state=path):
                response = self.request(server, "GET", path)
                self.assert_json_error(response, 404, "project_not_found")
                self.assert_no_forbidden_text(response.body, forbidden)
        symlink_doc_resp = self.request(
            server, "GET", "/api/projects/symlink-doc/documents/IDEA.md"
        )
        self.assert_json_error(symlink_doc_resp, 400, "symlink_rejected")
        self.assert_no_forbidden_text(symlink_doc_resp.body, forbidden)
        symlink_static = self.request(server, "GET", "/static/evil.css")
        self.assert_json_error(symlink_static, 400, "symlink_rejected")
        self.assert_no_forbidden_text(symlink_static.body, forbidden)
        self.assertEqual(self.request(server, "GET", "/").status, 200)

        after = fingerprint_tree(root)
        self.assertEqual(before, after)


# --------------------------------------------------------------------------- slow clients / caps


class SlowClientAndCapTests(ReadOnlyTestBase):
    @staticmethod
    def _worker_threads() -> list[threading.Thread]:
        return [
            t
            for t in threading.enumerate()
            if t.is_alive() and t.name.startswith("dashboard-http-worker-")
        ]

    def _assert_healthy(self, server: Any) -> None:
        response = self.request(server, "GET", "/api/health")
        self.assertEqual(response.status, 200)
        self.assert_security_headers(response)
        self.assert_envelope(response, ok=True)

    def test_slow_header_body_idle_and_nonreading_sse_timeout_evict_threads_return(self) -> None:
        self.guard_repository_writes()
        root = self.make_temp_dir("phase2-ro-slow-")
        info = fixtures.build_healthy_root(
            root, task_count=3, wave_count=1, event_count=5
        )
        static_root = self.make_static_root_in(root)
        config = DashboardConfig(
            data_root=root,
            static_root=static_root,
            clock=lambda: FIXED_NOW,
            port=0,
            host="127.0.0.1",
        )
        broker = sse.SseBroker(config, poll_interval=0.05)
        server = self.start_server(
            data_root=root,
            static_root=static_root,
            broker=broker,
            read_timeout=0.2,
            write_timeout=0.2,
        )
        host = f"127.0.0.1:{server.port}"
        self._assert_healthy(server)
        self.assertTrue(
            wait_until(lambda: self._worker_threads() == [], timeout=3.0),
            f"baseline worker threads did not settle: {self._worker_threads()}",
        )

        def recv_closed(sock: socket.socket) -> bytes:
            sock.settimeout(2.5)
            try:
                return sock.recv(1024)
            except (ConnectionResetError, socket.timeout, OSError):
                return b""

        # Idle client (no bytes).
        idle = socket.create_connection(("127.0.0.1", server.port), timeout=1.0)
        self.assertTrue(wait_until(lambda: server.active_connections == 1, timeout=2.0))
        try:
            data = recv_closed(idle)
        finally:
            idle.close()
        self.assertEqual(data, b"")
        self.assertTrue(wait_until(lambda: server.active_connections == 0, timeout=3.0))
        self.assertTrue(wait_until(lambda: self._worker_threads() == [], timeout=3.0))
        self._assert_healthy(server)

        # Slow header (partial request line/headers, never terminated).
        slow_header = socket.create_connection(("127.0.0.1", server.port), timeout=1.0)
        slow_header.sendall(
            f"GET /api/health HTTP/1.1\r\nHost: {host}\r\n".encode("latin-1")
        )
        try:
            data = recv_closed(slow_header)
        finally:
            slow_header.close()
        self.assertEqual(data, b"")
        self.assertTrue(wait_until(lambda: server.active_connections == 0, timeout=3.0))
        self.assertTrue(wait_until(lambda: self._worker_threads() == [], timeout=3.0))
        self._assert_healthy(server)

        # Slow body (declared Content-Length but incomplete body).
        slow_body = socket.create_connection(("127.0.0.1", server.port), timeout=1.0)
        slow_body.sendall(
            (
                f"GET /api/health HTTP/1.1\r\nHost: {host}\r\n"
                "Content-Type: application/json\r\nContent-Length: 10\r\n\r\n{"
            ).encode("latin-1")
        )
        try:
            data = recv_closed(slow_body)
        finally:
            slow_body.close()
        self.assertEqual(data, b"")
        self.assertTrue(wait_until(lambda: server.active_connections == 0, timeout=3.0))
        self.assertTrue(wait_until(lambda: self._worker_threads() == [], timeout=3.0))
        self._assert_healthy(server)

        # Real SSE disconnect cleanup.
        sock, status, _headers, rest = open_sse_socket(
            server.port,
            raw_payload("GET", f"/api/projects/{info.project_id}/events", host=host),
        )
        try:
            self.assertEqual(status, 200)
            frame_end = rest.find(b"\n\n")
            self.assertNotEqual(frame_end, -1)
            self.assertEqual(
                parse_sse_frame(rest[: frame_end + 2]).get("event"), "connected"
            )
        finally:
            sock.close()
        self.assertTrue(
            wait_until(
                lambda: broker.connection_count(info.project_id) == 0, timeout=4.0
            )
        )
        self.assertTrue(wait_until(lambda: broker.poller_count() == 0, timeout=4.0))
        self.assertTrue(server.wait_for_idle(timeout=4.0))
        self.assertTrue(wait_until(lambda: self._worker_threads() == [], timeout=3.0))
        self.assertTrue(
            wait_until(
                lambda: not any(
                    t.is_alive() and t.name == f"dashboard-sse-poller-{info.project_id}"
                    for t in threading.enumerate()
                ),
                timeout=3.0,
            ),
            "SSE poller thread did not exit",
        )
        self._assert_healthy(server)

        # Non-reading SSE client: huge frame + short write timeout -> server
        # marks write timeout and unsubscribes/closes within bounds.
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
                self.closed = False

            def subscribe(self, project_id: str, *, last_event_id: str | None = None) -> FakeSubscription:
                del project_id, last_event_id
                sub = FakeSubscription()
                self.subscriptions.append(sub)
                return sub

            def set_eviction_hook(self, hook: Any) -> None:
                del hook

            def close(self) -> None:
                self.closed = True

        fake_broker = FakeBroker()
        cap_server = self.start_server(
            data_root=root,
            static_root=static_root,
            broker=fake_broker,
            read_timeout=1.0,
            write_timeout=0.1,
        )
        cap_host = f"127.0.0.1:{cap_server.port}"
        non_reading = socket.create_connection(("127.0.0.1", cap_server.port), timeout=2.0)
        try:
            non_reading.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
            non_reading.sendall(
                raw_payload(
                    "GET", f"/api/projects/{info.project_id}/events", host=cap_host
                )
            )
            self.assertTrue(
                wait_until(lambda: len(fake_broker.subscriptions) == 1, timeout=2.0)
            )
            sub = fake_broker.subscriptions[0]
            self.assertTrue(sub.closed_event.wait(4.0), "expected SSE write timeout")
            self.assertTrue(sub.mark_timeout_called)
            self.assertTrue(sub.unsubscribe_event.wait(4.0), "expected unsubscribe")
            self.assertTrue(sub.unsubscribe_called)
        finally:
            non_reading.close()
        self.assertTrue(cap_server.wait_for_idle(timeout=4.0))
        self.assertTrue(wait_until(lambda: self._worker_threads() == [], timeout=3.0))
        self._assert_healthy(cap_server)

    def test_connection_worker_cap_returns_structured_503_and_recovers(self) -> None:
        self.guard_repository_writes()
        root = self.make_temp_dir("phase2-ro-cap-")
        fixtures.build_healthy_root(root, task_count=3, wave_count=1, event_count=5)
        static_root = self.make_static_root_in(root)
        server = self.start_server(
            data_root=root,
            static_root=static_root,
            connection_cap=4,
            worker_cap=2,
            read_timeout=2.0,
            write_timeout=1.0,
        )
        self.assertEqual(server.connection_cap, 2)
        host = f"127.0.0.1:{server.port}"
        sockets: list[socket.socket] = []
        try:
            for _ in range(2):
                s = socket.create_connection(("127.0.0.1", server.port), timeout=3.0)
                sockets.append(s)
            self.assertTrue(
                wait_until(lambda: server.active_connections == 2, timeout=3.0)
            )
            overload = parse_raw_response(
                raw_exchange(
                    server.port, raw_payload("GET", "/api/health", host=host)
                )
            )
            self.assertEqual(overload.status, 503)
            self.assert_security_headers(overload)
            self.assertEqual(overload.header("cache-control"), "no-store")
            self.assertIsNone(overload.header("etag"))
            env = self.assert_envelope(overload, ok=False)
            self.assertEqual(env["error"]["code"], "service_unavailable")
            self.assertEqual(
                env["error"]["details"],
                {"reason": "connection_cap", "cap": 2},
            )
            self.assert_no_forbidden_text(
                overload.body, [str(root), "Traceback", "plugin_token_sha256"]
            )
            self.assertEqual(server.active_connections, 2)
        finally:
            for s in sockets:
                s.close()
        self.assertTrue(server.wait_for_idle(timeout=4.0))
        self.assertTrue(
            wait_until(
                lambda: not [
                    t
                    for t in threading.enumerate()
                    if t.is_alive() and t.name.startswith("dashboard-http-worker-")
                ],
                timeout=3.0,
            )
        )
        recovered = self.request(server, "GET", "/api/health")
        self.assertEqual(recovered.status, 200)
        self.assert_security_headers(recovered)

    def test_host_origin_csp_and_security_headers_on_read_routes(self) -> None:
        self.guard_repository_writes()
        root = self.make_temp_dir("phase2-ro-headers-")
        info = fixtures.build_healthy_root(
            root, task_count=3, wave_count=1, event_count=5
        )
        static_root = self.make_static_root_in(root)
        server = self.start_server(data_root=root, static_root=static_root)
        port = server.port
        valid_hosts = [
            f"127.0.0.1:{port}",
            f"localhost:{port}",
            f"[::1]:{port}",
        ]
        for host in valid_hosts:
            with self.subTest(valid_host=host):
                response = parse_raw_response(
                    raw_exchange(port, raw_payload("GET", "/api/health", host=host))
                )
                self.assertEqual(response.status, 200)
                self.assert_security_headers(response)
        for host in (
            None,
            "",
            f"evil.example:{port}",
            f"127.0.0.1:{port + 1}",
            f"::1:{port}",
            f"localhost:{port + 1}",
        ):
            with self.subTest(bad_host=host):
                payload = (
                    b"GET /api/health HTTP/1.1\r\n\r\n"
                    if host is None
                    else raw_payload("GET", "/api/health", host=host)
                )
                response = parse_raw_response(raw_exchange(port, payload))
                self.assertEqual(response.status, 403)
                self.assert_security_headers(response)
                self.assertEqual(response.json()["error"]["code"], "forbidden_host")
        duplicate_host = (
            f"GET /api/health HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\nHost: 127.0.0.1:{port}\r\n\r\n"
        ).encode("latin-1")
        self.assertEqual(
            parse_raw_response(raw_exchange(port, duplicate_host)).json()["error"]["code"],
            "forbidden_host",
        )
        for origin in (
            f"http://127.0.0.1:{port}",
            f"http://localhost:{port}",
            f"http://[::1]:{port}",
        ):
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
                self.assert_security_headers(response)
        for origin in (
            "http://evil.example",
            "null",
            "file:///etc/passwd",
            f"http://127.0.0.1:{port + 1}",
            f"https://127.0.0.1:{port}",
        ):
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
                self.assertEqual(response.json()["error"]["code"], "forbidden_origin")

        # CSP/security headers on API/static/SSE/errors.
        for path, expected_cache in (
            ("/api/health", "no-store"),
            (f"/api/projects/{info.project_id}/activity?limit=1", "no-store"),
            ("/", "public, max-age=60"),
            ("/static/assets/module.mjs", "public, max-age=60"),
        ):
            response = self.request(server, "GET", path)
            self.assertEqual(response.status, 200)
            self.assert_security_headers(response)
            self.assertEqual(response.header("cache-control"), expected_cache)
        error = self.request(server, "GET", "/api/projects/bad!id")
        self.assertEqual(error.status, 400)
        self.assert_security_headers(error)
        self.assertEqual(error.header("cache-control"), "no-store")
        self.assertIsNone(error.header("etag"))
        sock, status, headers, rest = open_sse_socket(
            port,
            raw_payload(
                "GET",
                f"/api/projects/{info.project_id}/events",
                host=f"127.0.0.1:{port}",
            ),
        )
        try:
            self.assertEqual(status, 200)
            self.assert_security_headers(Response(status, headers, rest))
            self.assertEqual(headers.get("content-type"), "text/event-stream; charset=utf-8")
            self.assertEqual(headers.get("cache-control"), "no-store")
            self.assertIsNone(headers.get("etag"))
        finally:
            sock.close()
        self.assertTrue(
            wait_until(lambda: server.broker.connection_count(info.project_id) == 0, timeout=4.0)
        )
        self.assertTrue(wait_until(lambda: server.broker.poller_count() == 0, timeout=4.0))
        self.assertIn("default-src 'self'", CONTENT_SECURITY_POLICY)
        self.assertNotIn("unsafe-inline", CONTENT_SECURITY_POLICY)
        html = self.request(server, "GET", "/").text()
        self.assertNotIn("<script>", html)
        self.assertNotIn("<style", html)
        self.assertNotIn("http://", html)
        self.assertNotIn("https://", html)


if __name__ == "__main__":
    unittest.main()
