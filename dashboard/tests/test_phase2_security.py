"""Phase 2 security, canary, audit and error-path integration tests (T-020).

These tests exercise a real loopback ``dashboard.http.create_server`` instance
with injected temporary ``data_root``/``static_root`` fixtures.  The real
repository ``.autonomous`` state and real token are never read or modified.

Coverage:
* Mutating HTTP methods return 405 with ``Allow: GET, HEAD`` and zero state
  change.
* Host (absent/empty/duplicate/foreign/wrong-port/IPv6) and Origin checks,
  no CORS/cookies/auth, exact CSP and security headers on every response type.
* Filesystem boundary: raw/encoded traversal, NUL, backslash, duplicate
  slashes, symlinked projects/state/documents/static assets and cross-project
  isolation.
* Canary readable ``.runtime-token`` fixture: token value/hash/path,
  ``plugin_token_sha256``, ``ses_*`` and non-``ses`` session ids,
  session-like keys/history.details.session, absolute temp paths/raw stderr/
  tracebacks never appear across health, project list/detail, model-lock,
  agents, delegations, activity, documents, SSE, errors, HTML and logs.
* Static AST and dynamic instrumentation audits: dashboard production modules
  never open/read token/secret files or ``.opencode`` contents and never stat
  token/secret paths; symlinked fingerprint inputs are rejected before spawn.
* Corrupt-state/engine failure with absolute temp path/raw traceback yields a
  structured degraded response with no path/traceback in response or log.
* Unreadable/permission-denied state/config/catalog/document degrade in a
  sanitized way while other projects remain usable.
* Injected handler exceptions become sanitized 500 envelopes/logs.
* Canary session/control sequences in request path/query never reach logs.
"""
from __future__ import annotations

import ast
import atexit
import builtins
import contextlib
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
    agents_api,
    http as http_module,
    paths,
    projects_api,
    redaction,
    routes as routes_module,
    sse,
    store,
)
from dashboard import orchctl_adapter  # noqa: E402
from dashboard.config import (  # noqa: E402
    CONTENT_SECURITY_POLICY,
    SECURITY_HEADERS,
    DashboardConfig,
)
from dashboard.tests import fixtures  # noqa: E402

FIXED_NOW = datetime(2026, 12, 30, 12, 5, 0, tzinfo=timezone.utc)
REPO_ROOT = Path(__file__).resolve().parents[2]
STATIC_ROOT_FILES = {
    "index.html": (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<title>Security fixture</title></head><body><main><h1>Security</h1>"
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
    version: str = "HTTP/1.1",
) -> bytes:
    lines = [f"{method} {target} {version}"]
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


class SecurityTestBase(unittest.TestCase):
    maxDiff = None

    def make_temp_dir(self, prefix: str = "phase2-sec-") -> Path:
        td = tempfile.TemporaryDirectory(prefix=prefix)
        self.addCleanup(td.cleanup)
        return Path(td.name)

    def make_static_root(self, files: dict[str, str | bytes] | None = None) -> Path:
        root = self.make_temp_dir("phase2-sec-static-")
        merged = dict(STATIC_ROOT_FILES)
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
        data_root: Path,
        static_root: Path | None = None,
        **kwargs: Any,
    ) -> http_module.DashboardHTTPServer:
        static = static_root if static_root is not None else self.make_static_root()
        config = DashboardConfig(
            data_root=data_root,
            static_root=static,
            clock=lambda: FIXED_NOW,
            port=0,
            host="127.0.0.1",
        )
        kwargs.setdefault("read_timeout", 2.0)
        kwargs.setdefault("write_timeout", 2.0)
        kwargs.setdefault("log_stream", io.StringIO())
        server = http_module.create_server(config, **kwargs)
        thread = threading.Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.02},
            name=f"phase2-security-serve-{id(server)}",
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

    def assert_envelope(
        self,
        response: Response,
        *,
        ok: bool,
        revision: Any = ...,
    ) -> dict[str, Any]:
        self.assertEqual(response.header("content-type"), http_module.HTTP_JSON_CONTENT_TYPE)
        data = response.json()
        self.assertEqual(set(data.keys()), {"ok", "data", "error", "generated_at", "revision"})
        self.assertIs(data["ok"], ok)
        self.assertEqual(data["generated_at"], FIXED_NOW.isoformat(timespec="seconds"))
        if ok:
            self.assertIsNone(data["error"])
        else:
            self.assertIsNone(data["data"])
            self.assertIsInstance(data["error"], dict)
            self.assertIsInstance(data["error"].get("code"), str)
            self.assertIsInstance(data["error"].get("message"), str)
            self.assertTrue(data["error"]["message"])
            self.assertNotIn("\n", data["error"]["message"])
            self.assertNotIn("\r", data["error"]["message"])
        if revision is not ...:
            self.assertEqual(data["revision"], revision)
        return data

    def assert_no_forbidden_text(self, payload: bytes | str, values: list[str]) -> None:
        text = payload.decode("utf-8", "replace") if isinstance(payload, bytes) else payload
        for value in values:
            self.assertNotIn(value, text, msg=f"forbidden value leaked: {value!r}")

    def assert_json_error(
        self,
        response: Response,
        status: int,
        code: str,
        *,
        forbidden: list[str] | None = None,
        revision: Any = ...,
    ) -> dict[str, Any]:
        self.assertEqual(response.status, status)
        self.assert_security_headers(response)
        self.assertEqual(response.header("cache-control"), "no-store")
        self.assertIsNone(response.header("etag"))
        envelope = self.assert_envelope(response, ok=False, revision=revision)
        self.assertEqual(envelope["error"]["code"], code)
        values = ["Traceback", 'File "', ".runtime-token", "plugin_token_sha256"]
        if forbidden:
            values.extend(forbidden)
        self.assert_no_forbidden_text(response.body, values)
        return envelope


def build_canary_root(root: Path) -> fixtures.FixtureInfo:
    """Build the canary fixture with explicit structured canary injections.

    The base fixture already contains a readable 0600 synthetic
    ``.runtime-token`` and canary session ids in tasks, observations,
    delegation checks, violations, reviews and history.  The fixture's
    free-text canary note is normalized to a keyed form (the contract's
    free-text keyed-pair rule) and additional structured canary fields and a
    canary Markdown document are injected so every endpoint/log/error path is
    exercised by the canary checks.
    """
    info = fixtures.build_variant_root(root, "canary")
    pid = info.project_id
    root_text = str(root)
    token = fixtures.CANARY_TOKEN
    token_hash = info.token_sha256
    token_path_rel = fixtures.TOKEN_REL
    token_path_abs = f"{root_text}/{token_path_rel}"
    canary_ses = fixtures.CANARY_SES_SESSION
    canary_plain = fixtures.CANARY_NON_SES_SESSION
    canary_source = fixtures.CANARY_NON_SES_SOURCE
    dirty = (
        f"canary {canary_ses} session_id={canary_plain} "
        f"source_session_id={canary_source} token={token} "
        f"plugin_token_sha256={token_hash} token_path={token_path_abs} "
        f"{root_text}/.autonomous/projects/{pid}/state.json "
        "Traceback (most recent call last):\n"
        f'  File "{root_text}/orchestration/orchctl.py", line 9, in main\n'
        f"RuntimeError: raw stderr leak {token}\n"
    )
    state = read_json(info.state_path)
    # Normalize the fixture's unkeyed free-text note into a keyed canary shape.
    for event in state.get("history", []):
        details = event.get("details") if isinstance(event, dict) else None
        if isinstance(details, dict):
            note = details.get("note")
            if isinstance(note, str) and canary_plain in note:
                details["note"] = (
                    f"Canary event {canary_ses} session_id={canary_plain}"
                )
    state["idea"] = dirty
    state["updated_at"] = "2026-12-30T12:04:59+00:00"
    # Structured canary history event with history.details.session non-ses.
    task_id = sorted(state["tasks"])[0]
    state["history"].append(
        {
            "at": "2026-12-30T12:04:59+00:00",
            "event": "task_progress",
            "details": {
                "task": task_id,
                "session": canary_plain,
                "session_id": canary_ses,
                "source_session_id": canary_source,
                "parent_session_extra": canary_plain,
                "orchestrator_sessions": [canary_ses, canary_plain],
                "history": {"details": {"session": canary_plain}},
                "token_path": token_path_abs,
                "plugin_token_sha256": token_hash,
                "token": token,
                "note": dirty,
            },
        }
    )
    existing_finding = False
    for review in state.get("reviews", []):
        for finding in review.get("findings", []):
            if not existing_finding:
                finding["description"] = dirty
                existing_finding = True
    violations = state.get("project", {}).get("model_lock", {}).get("violations", [])
    if isinstance(violations, list) and violations:
        violations[0]["reason"] = dirty
        violations[0]["remediation"] = dirty
    write_json(info.state_path, state)
    fixtures.load_engine_module(root).render_all(root, state)
    quality_dir = info.project_dir / "QUALITY"
    quality_dir.mkdir(parents=True, exist_ok=True)
    (quality_dir / "canary-security.md").write_text(
        "# Canary security document\n\n" + dirty + "\nsession_id=" + canary_plain + "\n",
        encoding="utf-8",
    )
    info.state = state
    info.extra = {
        **info.extra,
        "canary_dirty": dirty,
        "canary_doc_id": "QUALITY/canary-security.md",
    }
    return info


def canary_forbidden(root: Path, info: fixtures.FixtureInfo) -> list[str]:
    return [
        fixtures.CANARY_TOKEN,
        info.token_sha256,
        "plugin_token_sha256",
        fixtures.TOKEN_REL,
        str(root / fixtures.TOKEN_REL),
        str(root),
        fixtures.CANARY_SES_SESSION,
        fixtures.CANARY_NON_SES_SESSION,
        fixtures.CANARY_NON_SES_SOURCE,
        "Traceback",
        'File "',
        "RuntimeError",
    ]


# --------------------------------------------------------------------------- method / transport security


class TransportSecurityTests(SecurityTestBase):
    def _healthy_server(self) -> tuple[Any, Path, str]:
        root = self.make_temp_dir("phase2-sec-transport-")
        info = fixtures.build_healthy_root(root, task_count=3, wave_count=1, event_count=5)
        server = self.start_server(data_root=root)
        return server, root, info.project_id

    def test_mutating_methods_405_before_route_handling_no_state_change(self) -> None:
        server, root, pid = self._healthy_server()
        host = f"127.0.0.1:{server.port}"
        state_path = root / ".autonomous" / "projects" / pid / "state.json"
        before = state_path.read_bytes()
        paths_to_test = (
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
        )
        methods = ["POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "CONNECT", "PROPFIND"]
        for method in methods:
            for path in paths_to_test:
                with self.subTest(method=method, path=path):
                    response = parse_raw_response(
                        raw_exchange(server.port, raw_payload(method, path, host=host))
                    )
                    self.assertEqual(response.status, 405)
                    self.assertEqual(response.header("allow"), "GET, HEAD")
                    self.assert_security_headers(response)
                    self.assertEqual(response.header("cache-control"), "no-store")
                    self.assertIsNone(response.header("etag"))
                    self.assertNotEqual(
                        response.header("content-type"), "text/event-stream; charset=utf-8"
                    )
                    env = self.assert_envelope(response, ok=False, revision=None)
                    self.assertEqual(env["error"]["code"], "method_not_allowed")
        self.assertEqual(state_path.read_bytes(), before)

    def test_host_and_origin_validation_edge_cases(self) -> None:
        server, _root, _pid = self._healthy_server()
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
                self.assert_envelope(response, ok=True, revision=None)

        bad_hosts = [
            None,
            "",
            f"evil.example:{port}",
            f"127.0.0.1:{port + 1}",
            f"localhost:{port + 1}",
            f"[::1]:{port + 1}",
            "127.0.0.1",
            "localhost",
            f"::1:{port}",
            f"localhost.:{port}",
            f"127.0.0.1:{port}, evil.example",
            f"127.0.0.1:{port} evil",
        ]
        for host in bad_hosts:
            with self.subTest(bad_host=host):
                if host is None:
                    payload = b"GET /api/health HTTP/1.1\r\n\r\n"
                else:
                    payload = raw_payload("GET", "/api/health", host=host)
                response = parse_raw_response(raw_exchange(port, payload))
                self.assert_json_error(
                    response, 403, "forbidden_host", revision=None
                )

        duplicate_host = (
            f"GET /api/health HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\n"
            f"Host: localhost:{port}\r\n\r\n"
        ).encode("latin-1")
        self.assert_json_error(
            parse_raw_response(raw_exchange(port, duplicate_host)),
            403,
            "forbidden_host",
            revision=None,
        )

        valid_origins = [f"http://{host}" for host in valid_hosts]
        for origin in valid_origins:
            with self.subTest(valid_origin=origin):
                response = parse_raw_response(
                    raw_exchange(
                        port,
                        raw_payload(
                            "GET", "/api/health", host=f"127.0.0.1:{port}", origin=origin
                        ),
                    )
                )
                self.assertEqual(response.status, 200)
                self.assert_security_headers(response)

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
                            "GET", "/api/health", host=f"127.0.0.1:{port}", origin=origin
                        ),
                    )
                )
                self.assert_json_error(
                    response, 403, "forbidden_origin", revision=None
                )

        duplicate_origin = (
            f"GET /api/health HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\n"
            f"Origin: http://127.0.0.1:{port}\r\n"
            f"Origin: http://localhost:{port}\r\n\r\n"
        ).encode("latin-1")
        self.assert_json_error(
            parse_raw_response(raw_exchange(port, duplicate_origin)),
            403,
            "forbidden_origin",
            revision=None,
        )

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

        # Incoming Cookie/Authorization headers never produce response cookies/auth.
        arbitrary = parse_raw_response(
            raw_exchange(
                port,
                raw_payload(
                    "GET",
                    "/api/health",
                    host=f"127.0.0.1:{port}",
                    headers={"Cookie": "session=secret", "Authorization": "Bearer secret"},
                ),
            )
        )
        self.assertEqual(arbitrary.status, 200)
        self.assert_security_headers(arbitrary)

    def test_csp_security_headers_all_response_types_and_static_shell_audit(self) -> None:
        root = self.make_temp_dir("phase2-sec-headers-")
        info = fixtures.build_healthy_root(root, task_count=3, wave_count=1, event_count=5)
        server = self.start_server(data_root=root)
        pid = info.project_id
        host = f"127.0.0.1:{server.port}"

        self.assertIn("default-src 'self'", CONTENT_SECURITY_POLICY)
        self.assertNotIn("unsafe-inline", CONTENT_SECURITY_POLICY)
        self.assertNotIn("*", CONTENT_SECURITY_POLICY)

        api_ok = self.request(server, "GET", "/api/health")
        self.assertEqual(api_ok.status, 200)
        self.assert_security_headers(api_ok)
        self.assertEqual(api_ok.header("cache-control"), "no-store")

        error_400 = self.request(server, "GET", f"/api/projects/{pid}/activity?limit=0")
        self.assertEqual(error_400.status, 400)
        self.assert_security_headers(error_400)

        not_found = self.request(server, "GET", "/api/unknown")
        self.assertEqual(not_found.status, 404)
        self.assert_security_headers(not_found)

        _sock, status, headers, rest = open_sse_socket(
            server.port, raw_payload("GET", f"/api/projects/{pid}/events", host=host)
        )
        try:
            sse_resp = Response(status, headers, rest)
            self.assertEqual(status, 200)
            self.assert_security_headers(sse_resp)
            self.assertEqual(sse_resp.header("cache-control"), "no-store")
            self.assertIsNone(sse_resp.header("etag"))
        finally:
            _sock.close()
        self.assertTrue(wait_until(lambda: server.broker.connection_count(pid) == 0, timeout=4.0))
        self.assertTrue(wait_until(lambda: server.broker.poller_count() == 0, timeout=4.0))

        static_ok = self.request(server, "GET", "/static/assets/app.css")
        self.assertEqual(static_ok.status, 200)
        self.assert_security_headers(static_ok)
        self.assertEqual(static_ok.header("cache-control"), "public, max-age=60")
        static_head = self.request(server, "HEAD", "/static/assets/app.css")
        self.assertEqual(static_head.status, 200)
        self.assertEqual(static_head.body, b"")
        self.assert_security_headers(static_head)
        index = self.request(server, "GET", "/")
        self.assertEqual(index.status, 200)
        self.assert_security_headers(index)
        self.assertEqual(index.header("content-type"), "text/html; charset=utf-8")
        # Static shell must not contain inline scripts/styles/event attributes or
        # third-party URLs.
        html = index.text()
        self.assertNotIn("<script>", html)
        self.assertNotIn("<style", html)
        self.assertNotIn("javascript:", html)
        self.assertNotIn("http://", html)
        self.assertNotIn("https://", html)

        # The repository static shell (read-only) is also CSP compliant.
        real_index = (REPO_ROOT / "dashboard" / "static" / "index.html").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("<script>", real_index)
        self.assertNotIn("<style", real_index)
        self.assertNotIn("javascript:", real_index)
        self.assertNotIn("style=", real_index)
        self.assertNotIn("http://", real_index)
        self.assertNotIn("https://", real_index)
        self.assertNotRegex(real_index, r"(?i)\son[a-z]+\s*=")


# --------------------------------------------------------------------------- filesystem boundary


class FilesystemBoundaryTests(SecurityTestBase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="phase2-sec-fs-")
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.root = Path(cls._tmp.name)
        cls.info = fixtures.build_healthy_root(
            cls.root, "alpha-project", task_count=3, wave_count=1, event_count=5
        )
        engine = fixtures.EngineInfo(
            root=cls.root,
            token=cls.info.token,
            token_sha256=cls.info.token_sha256,
            plugin_sha256=cls.info.plugin_sha256,
            agent_count=29,
        )
        cls.beta = fixtures.add_project(
            cls.root, "beta-project", task_count=3, wave_count=1, event_count=5, engine=engine
        )
        beta_state = read_json(cls.beta.state_path)
        beta_state["idea"] = "BETA-CANARY-ONLY project idea"
        write_json(cls.beta.state_path, beta_state)
        (cls.beta.project_dir / "IDEA.md").write_text(
            "# Beta\n\nBETA-CANARY-ONLY document\n", encoding="utf-8"
        )

        # Symlinked project directory -> outside content canary.
        outside_project = cls.root / "outside-linked-project"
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
            "# Outside\n\nCANARY-OUTSIDE-PROJECT\n", encoding="utf-8"
        )
        (cls.root / ".autonomous/projects/linked-project").symlink_to(
            outside_project, target_is_directory=True
        )

        # Symlinked state file.
        sym_state_project = fixtures.add_project(
            cls.root,
            "symlink-state",
            task_count=3,
            wave_count=1,
            event_count=5,
            engine=engine,
        )
        outside_state = cls.root / "outside-state.json"
        outside_state.write_bytes(sym_state_project.state_path.read_bytes())
        sym_state_project.state_path.unlink()
        sym_state_project.state_path.symlink_to(outside_state)

        # Symlinked document file.
        sym_doc_project = fixtures.add_project(
            cls.root,
            "symlink-doc",
            task_count=3,
            wave_count=1,
            event_count=5,
            engine=engine,
        )
        outside_doc = cls.root / "outside-IDEA.md"
        outside_doc.write_text("# Outside doc\n\nCANARY-OUTSIDE-DOCUMENT\n", encoding="utf-8")
        sym_doc_project.project_dir.joinpath("IDEA.md").unlink()
        sym_doc_project.project_dir.joinpath("IDEA.md").symlink_to(outside_doc)

        cls.static_root = cls.root / "dashboard" / "static"
        for rel, content in STATIC_ROOT_FILES.items():
            path = cls.static_root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        outside_static = cls.root / "outside-static.css"
        outside_static.write_text("/* CANARY-OUTSIDE-STATIC */\n", encoding="utf-8")
        (cls.static_root / "evil.css").symlink_to(outside_static)
        cls.outside_static = outside_static

    def test_traversal_encoded_nul_backslash_duplicate_slash_and_cross_project(self) -> None:
        server = self.start_server(data_root=self.root, static_root=self.static_root)
        host = f"127.0.0.1:{server.port}"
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
        forbidden = [
            "BETA-CANARY-ONLY",
            "CANARY-OUTSIDE-DOCUMENT",
            "CANARY-OUTSIDE-STATIC",
            str(self.root),
            "Traceback",
        ]
        for target, expected_code in cases:
            with self.subTest(target=target):
                response = parse_raw_response(
                    raw_exchange(
                        port=server.port,
                        payload=f"GET {target} HTTP/1.1\r\nHost: {host}\r\n\r\n".encode(
                            "latin-1"
                        ),
                    )
                )
                self.assertEqual(response.status, 400)
                self.assert_security_headers(response)
                env = self.assert_envelope(response, ok=False, revision=None)
                self.assertEqual(env["error"]["code"], expected_code)
                self.assert_no_forbidden_text(response.body, forbidden)
        for target, expected_code in (
            ("/api/projects/alpha-project/documents/TASKS%5cT-001.md", "encoded_path"),
            ("/api/projects/alpha-project/documents/TASKS%2fT-001.md", "encoded_path"),
            ("/api/projects/%2e/activity", "encoded_path"),
        ):
            with self.subTest(target=target):
                response = parse_raw_response(
                    raw_exchange(
                        server.port,
                        f"GET {target} HTTP/1.1\r\nHost: {host}\r\n\r\n".encode("latin-1"),
                    )
                )
                self.assertEqual(response.status, 400)
                self.assertEqual(response.json()["error"]["code"], expected_code)

        nul_target = (
            b"GET /api/health\x00 HTTP/1.1\r\nHost: " + host.encode("latin-1") + b"\r\n\r\n"
        )
        nul_resp = parse_raw_response(raw_exchange(server.port, nul_target))
        self.assert_json_error(nul_resp, 400, "nul_byte", revision=None)

        absolute_target = parse_raw_response(
            raw_exchange(
                server.port,
                f"GET /etc/passwd HTTP/1.1\r\nHost: {host}\r\n\r\n".encode("latin-1"),
            )
        )
        self.assertEqual(absolute_target.status, 404)
        self.assertEqual(absolute_target.json()["error"]["code"], "not_found")

        # Cross-project isolation: alpha responses never include beta's marker.
        json_paths = [
            "/api/projects/alpha-project",
            "/api/projects/alpha-project/health",
            "/api/projects/alpha-project/model-lock",
            "/api/projects/alpha-project/agents",
            "/api/projects/alpha-project/delegations",
            "/api/projects/alpha-project/activity?limit=500",
            "/api/projects/alpha-project/documents",
            "/api/projects/alpha-project/documents/IDEA.md",
        ]
        for path in json_paths:
            with self.subTest(cross_project=path):
                response = self.request(server, "GET", path)
                self.assertEqual(response.status, 200)
                self.assert_no_forbidden_text(
                    response.body,
                    ["BETA-CANARY-ONLY", "beta-project", "CANARY-OUTSIDE-DOCUMENT"],
                )
        cross_attempt = self.request(
            server,
            "GET",
            "/api/projects/alpha-project/documents/../beta-project/IDEA.md",
        )
        self.assert_json_error(cross_attempt, 400, "path_traversal", revision=None)
        self.assert_no_forbidden_text(
            cross_attempt.body, ["BETA-CANARY-ONLY", "beta-project"]
        )

    def test_symlinked_projects_state_documents_static_and_events_rejected(self) -> None:
        server = self.start_server(data_root=self.root, static_root=self.static_root)
        host = f"127.0.0.1:{server.port}"
        forbidden = [
            "CANARY-OUTSIDE-PROJECT",
            "CANARY-OUTSIDE-DOCUMENT",
            "CANARY-OUTSIDE-STATIC",
            "BETA-CANARY-ONLY",
            str(self.root),
        ]

        listing = self.request(server, "GET", "/api/projects")
        self.assertEqual(listing.status, 200)
        ids = [entry["project_id"] for entry in listing.json()["data"]["projects"]]
        self.assertNotIn("linked-project", ids)
        by_id = {entry["project_id"]: entry for entry in listing.json()["data"]["projects"]}
        self.assertEqual(by_id["symlink-state"]["error_code"], "symlink_rejected")
        self.assertTrue(by_id["symlink-state"]["degraded"])
        self.assert_no_forbidden_text(
            listing.body,
            [
                "CANARY-OUTSIDE-PROJECT",
                "CANARY-OUTSIDE-DOCUMENT",
                "CANARY-OUTSIDE-STATIC",
                str(self.root),
            ],
        )

        linked_paths = [
            "/api/projects/linked-project",
            "/api/projects/linked-project/health",
            "/api/projects/linked-project/model-lock",
            "/api/projects/linked-project/agents",
            "/api/projects/linked-project/delegations",
            "/api/projects/linked-project/activity",
            "/api/projects/linked-project/documents",
            "/api/projects/linked-project/documents/IDEA.md",
        ]
        for path in linked_paths:
            with self.subTest(path=path):
                response = self.request(server, "GET", path)
                self.assert_json_error(
                    response, 404, "project_not_found", revision=None, forbidden=forbidden
                )

        events_resp = parse_raw_response(
            raw_exchange(
                server.port,
                raw_payload("GET", "/api/projects/linked-project/events", host=host),
            )
        )
        self.assert_json_error(
            events_resp, 404, "project_not_found", revision=None, forbidden=forbidden
        )

        for path in (
            "/api/projects/symlink-state",
            "/api/projects/symlink-state/health",
            "/api/projects/symlink-state/model-lock",
            "/api/projects/symlink-state/agents",
            "/api/projects/symlink-state/activity",
            "/api/projects/symlink-state/documents",
        ):
            with self.subTest(symlink_state=path):
                response = self.request(server, "GET", path)
                self.assert_json_error(
                    response, 404, "project_not_found", revision=None, forbidden=forbidden
                )

        symlink_doc_state_path = (
            self.root / ".autonomous" / "projects" / "symlink-doc" / "state.json"
        )
        symlink_doc_revision = "sha256:" + hashlib.sha256(
            symlink_doc_state_path.read_bytes()
        ).hexdigest()
        symlink_doc = self.request(
            server, "GET", "/api/projects/symlink-doc/documents/IDEA.md"
        )
        self.assert_json_error(
            symlink_doc,
            400,
            "symlink_rejected",
            revision=symlink_doc_revision,
            forbidden=forbidden,
        )
        symlink_doc_list = self.request(
            server, "GET", "/api/projects/symlink-doc/documents"
        )
        self.assertEqual(symlink_doc_list.status, 200)
        listed_ids = [
            entry["doc_id"] for entry in symlink_doc_list.json()["data"]["documents"]
        ]
        self.assertNotIn("IDEA.md", listed_ids)
        self.assert_no_forbidden_text(symlink_doc_list.body, forbidden)

        symlink_static = self.request(server, "GET", "/static/evil.css")
        self.assert_json_error(
            symlink_static, 400, "symlink_rejected", revision=None, forbidden=forbidden
        )
        self.assertEqual(self.request(server, "GET", "/").status, 200)


# --------------------------------------------------------------------------- HTTP response/log security


class HttpResponseSecurityTests(SecurityTestBase):
    def test_injected_handler_exception_sanitized_500_envelope_and_logs(self) -> None:
        root = self.make_temp_dir("phase2-sec-inject-")
        info = build_canary_root(root)
        logs = io.StringIO()
        server = self.start_server(data_root=root, log_stream=logs)
        forbidden = canary_forbidden(root, info)
        forbidden_log = [item for item in forbidden if item != "RuntimeError"]
        injected = RuntimeError(
            info.extra["canary_dirty"]
            + f" {fixtures.CANARY_SES_SESSION} {fixtures.CANARY_NON_SES_SESSION} "
            + f"{fixtures.CANARY_NON_SES_SOURCE} {fixtures.TOKEN_REL} "
            + f"{root}/.autonomous/projects/{info.project_id}/state.json "
            + f"plugin_token_sha256={info.token_sha256} token={fixtures.CANARY_TOKEN}"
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
        self.assert_no_forbidden_text(response.body, forbidden)
        self.assertTrue(
            wait_until(lambda: "GET /api/projects 500" in logs.getvalue(), timeout=2.0)
        )
        log_text = logs.getvalue()
        self.assert_no_forbidden_text(log_text, forbidden_log)
        self.assertIn("GET /api/projects 500", log_text)
        self.assertIn("internal_error", log_text)
        self.assertIn("error_type=RuntimeError", log_text)
        for line in log_text.splitlines():
            self.assertTrue(line.startswith("dashboard: "), line)
            self.assertNotIn("\r", line)

    def test_corrupt_state_engine_failure_stderr_path_traceback_sanitized(self) -> None:
        # 1) Synthetic engine failure whose JSON error contains the absolute
        #    temp-root path, raw traceback, token path/hash/value and canaries.
        root = self.make_temp_dir("phase2-sec-engine-json-")
        info = fixtures.build_healthy_root(root, task_count=3, wave_count=1, event_count=5)
        dirty_error = (
            f"engine failed reading {root}/.autonomous/projects/{info.project_id}/state.json "
            f"{fixtures.TOKEN_REL} token={fixtures.CANARY_TOKEN} "
            f"plugin_token_sha256={info.token_sha256} ses_CANARY_secret_123 "
            f"session_id={fixtures.CANARY_NON_SES_SESSION}\n"
            "Traceback (most recent call last):\n"
            f'  File "{root}/orchestration/orchctl.py", line 9, in main\n'
            "RuntimeError: boom"
        )
        script = (
            "import json, sys\n"
            f"error_text = {json.dumps(dirty_error)}\n"
            "sys.stderr.write(json.dumps({'ok': False, 'error': error_text}))\n"
            "sys.exit(2)\n"
        )
        (root / "orchestration" / "orchctl.py").write_text(script, encoding="utf-8")
        logs = io.StringIO()
        server = self.start_server(data_root=root, log_stream=logs)
        forbidden = [
            str(root),
            "Traceback",
            'File "',
            "RuntimeError",
            "plugin_token_sha256",
            fixtures.TOKEN_REL,
            fixtures.CANARY_TOKEN,
            info.token_sha256,
            "ses_CANARY_secret_123",
            fixtures.CANARY_NON_SES_SESSION,
        ]
        response = self.request(server, "GET", f"/api/projects/{info.project_id}/health")
        self.assert_json_error(
            response,
            503,
            "engine_degraded",
            revision="sha256:" + hashlib.sha256(info.state_path.read_bytes()).hexdigest(),
            forbidden=forbidden,
        )
        self.assertEqual(server.adapter.spawn_count, 1)
        self.assertTrue(
            wait_until(
                lambda: "/api/projects/{projectId}/health 503" in logs.getvalue(),
                timeout=2.0,
            )
        )
        log_text = logs.getvalue()
        self.assert_no_forbidden_text(log_text, forbidden)
        self.assertIn("/api/projects/{projectId}/health 503", log_text)

        # 2) Raw non-JSON stderr traceback is never exposed; generic message only.
        root2 = self.make_temp_dir("phase2-sec-engine-raw-")
        info2 = fixtures.build_healthy_root(root2, task_count=3, wave_count=1, event_count=5)
        raw_stderr = (
            "Traceback (most recent call last):\n"
            f'  File "{root2}/orchestration/orchctl.py", line 4, in main\n'
            "    raise RuntimeError('boom')\n"
            f"RuntimeError: raw stderr {root2}/state.json {fixtures.TOKEN_REL} "
            f"token={fixtures.CANARY_TOKEN} plugin_token_sha256={info2.token_sha256}\n"
        )
        raw_script = (
            "import sys\n"
            f"sys.stderr.write({json.dumps(raw_stderr)})\n"
            "sys.exit(2)\n"
        )
        (root2 / "orchestration" / "orchctl.py").write_text(raw_script, encoding="utf-8")
        logs2 = io.StringIO()
        server2 = self.start_server(data_root=root2, log_stream=logs2)
        raw_response = self.request(
            server2, "GET", f"/api/projects/{info2.project_id}/health"
        )
        raw_forbidden = [
            str(root2),
            "Traceback",
            'File "',
            "RuntimeError",
            "raw stderr",
            fixtures.TOKEN_REL,
            fixtures.CANARY_TOKEN,
            info2.token_sha256,
            "plugin_token_sha256",
        ]
        raw_env = self.assert_json_error(
            raw_response,
            503,
            "engine_degraded",
            forbidden=raw_forbidden,
        )
        self.assertEqual(raw_env["error"]["message"], "engine command failed with exit code 2")
        self.assertTrue(wait_until(lambda: logs2.getvalue().strip() != "", timeout=2.0))
        self.assert_no_forbidden_text(logs2.getvalue(), raw_forbidden)

        # 3) Corrupt canonical state itself returns structured corrupt_state
        #    without spawning the engine and without leaking paths.
        root3 = self.make_temp_dir("phase2-sec-corrupt-")
        corrupt = fixtures.build_variant_root(root3, "corrupt-state")
        logs3 = io.StringIO()
        server3 = self.start_server(data_root=root3, log_stream=logs3)
        corrupt_response = self.request(
            server3, "GET", f"/api/projects/{corrupt.project_id}/health"
        )
        self.assert_json_error(
            corrupt_response,
            503,
            "corrupt_state",
            revision=None,
            forbidden=[str(root3), "Traceback", fixtures.TOKEN_REL, "plugin_token_sha256"],
        )
        self.assertEqual(server3.adapter.spawn_count, 0)
        self.assertTrue(wait_until(lambda: logs3.getvalue().strip() != "", timeout=2.0))
        self.assert_no_forbidden_text(
            logs3.getvalue(), [str(root3), "Traceback", fixtures.TOKEN_REL]
        )

    def test_unreadable_state_config_catalog_document_degraded_other_projects_work(self) -> None:
        root = self.make_temp_dir("phase2-sec-unreadable-")
        info_good = fixtures.build_healthy_root(
            root, "good-project", task_count=3, wave_count=1, event_count=5
        )
        engine = fixtures.EngineInfo(
            root=root,
            token=info_good.token,
            token_sha256=info_good.token_sha256,
            plugin_sha256=info_good.plugin_sha256,
            agent_count=29,
        )
        unreadable_state = fixtures.add_project(
            root, "unreadable-state", task_count=3, wave_count=1, event_count=5, engine=engine
        )
        unreadable_config = fixtures.add_project(
            root, "unreadable-config", task_count=3, wave_count=1, event_count=5, engine=engine
        )
        unreadable_doc = fixtures.add_project(
            root, "unreadable-doc", task_count=3, wave_count=1, event_count=5, engine=engine
        )
        os.chmod(unreadable_state.state_path, 0o000)
        os.chmod(unreadable_config.config_path, 0o000)
        os.chmod(unreadable_doc.project_dir / "IDEA.md", 0o000)
        self.addCleanup(lambda: os.chmod(unreadable_doc.project_dir / "IDEA.md", 0o600))
        self.addCleanup(lambda: os.chmod(unreadable_config.config_path, 0o600))
        self.addCleanup(lambda: os.chmod(unreadable_state.state_path, 0o600))

        logs = io.StringIO()
        server = self.start_server(data_root=root, log_stream=logs)
        forbidden = [
            str(root),
            "Permission denied",
            "EACCES",
            "Traceback",
            "plugin_token_sha256",
            ".runtime-token",
        ]

        listing = self.request(server, "GET", "/api/projects")
        self.assertEqual(listing.status, 200)
        by_id = {e["project_id"]: e for e in listing.json()["data"]["projects"]}
        self.assertFalse(by_id["good-project"]["degraded"])
        self.assertEqual(by_id["unreadable-state"]["error_code"], "state_unreadable")
        self.assertEqual(by_id["unreadable-config"]["error_code"], "config_unreadable")
        self.assert_no_forbidden_text(listing.body, forbidden)

        for path, code in (
            ("/api/projects/unreadable-state", "state_unreadable"),
            ("/api/projects/unreadable-state/activity", "state_unreadable"),
            ("/api/projects/unreadable-config", "config_unreadable"),
            ("/api/projects/unreadable-config/agents", "config_unreadable"),
        ):
            with self.subTest(path=path):
                response = self.request(server, "GET", path)
                self.assert_json_error(
                    response, 503, code, revision=None, forbidden=forbidden
                )

        doc_state_revision = "sha256:" + hashlib.sha256(
            (root / ".autonomous/projects/unreadable-doc/state.json").read_bytes()
        ).hexdigest()
        doc_response = self.request(
            server, "GET", "/api/projects/unreadable-doc/documents/IDEA.md"
        )
        self.assert_json_error(
            doc_response, 503, "unreadable", revision=doc_state_revision, forbidden=forbidden
        )

        # Other projects and routes remain usable.
        good_detail = self.request(server, "GET", "/api/projects/good-project")
        self.assertEqual(good_detail.status, 200)
        good_activity = self.request(
            server, "GET", "/api/projects/good-project/activity?limit=5"
        )
        self.assertEqual(good_activity.status, 200)
        good_doc = self.request(
            server, "GET", "/api/projects/good-project/documents/IDEA.md"
        )
        self.assertEqual(good_doc.status, 200)
        self.assertTrue(wait_until(lambda: logs.getvalue().strip() != "", timeout=2.0))
        self.assert_no_forbidden_text(logs.getvalue(), forbidden)

        # Unreadable catalog degrades /agents sanitized while other routes work.
        root2 = self.make_temp_dir("phase2-sec-unreadable-catalog-")
        fixtures.build_healthy_root(root2, "catalog-good", task_count=3, wave_count=1, event_count=5)
        catalog = root2 / "orchestration" / "agent-catalog.json"
        os.chmod(catalog, 0o000)
        self.addCleanup(lambda: os.chmod(catalog, 0o600))
        logs2 = io.StringIO()
        server2 = self.start_server(data_root=root2, log_stream=logs2)
        catalog_resp = self.request(server2, "GET", "/api/projects/catalog-good/agents")
        self.assert_json_error(
            catalog_resp,
            503,
            "degraded",
            revision="sha256:"
            + hashlib.sha256(
                (root2 / ".autonomous/projects/catalog-good/state.json").read_bytes()
            ).hexdigest(),
            forbidden=forbidden + [str(root2)],
        )
        self.assertEqual(
            self.request(server2, "GET", "/api/projects/catalog-good/activity?limit=5").status,
            200,
        )
        self.assertEqual(self.request(server2, "GET", "/api/projects").status, 200)
        self.assertEqual(self.request(server2, "GET", "/api/health").status, 200)
        self.assertTrue(wait_until(lambda: logs2.getvalue().strip() != "", timeout=2.0))
        self.assert_no_forbidden_text(logs2.getvalue(), forbidden + [str(root2)])


# --------------------------------------------------------------------------- canary and logs


class CanaryLeakTests(SecurityTestBase):
    def assert_no_sensitive_structure(self, payload: Any) -> None:
        allowed_session_values = {
            None,
            "",
            redaction.REDACTED_SESSION_LABEL,
            redaction.REDACTED_OPAQUE_SESSION_LABEL,
        }
        if isinstance(payload, dict):
            for key, item in payload.items():
                self.assertFalse(
                    redaction.is_sensitive_key(key),
                    msg=f"sensitive key leaked: {key!r}",
                )
                if redaction.is_session_key(key):
                    if isinstance(item, list):
                        for entry in item:
                            self.assertIn(entry, allowed_session_values)
                    else:
                        self.assertIn(item, allowed_session_values)
                self.assert_no_sensitive_structure(item)
        elif isinstance(payload, list):
            for item in payload:
                self.assert_no_sensitive_structure(item)

    def test_canary_readable_token_no_leak_across_all_surfaces_and_logs(self) -> None:
        root = self.make_temp_dir("phase2-sec-canary-")
        info = build_canary_root(root)
        pid = info.project_id
        token_mode = info.extra["token_mode"]
        self.assertEqual(token_mode & stat.S_IRUSR, stat.S_IRUSR)
        self.assertEqual(len(fixtures.CANARY_TOKEN), 64)
        self.assertEqual(
            info.extra["token_path"], root / fixtures.TOKEN_REL
        )

        static_root = self.make_static_root()
        logs = io.StringIO()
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
            log_stream=logs,
            broker=broker,
        )
        forbidden = canary_forbidden(root, info)
        endpoints = [
            "/api/health",
            "/api/projects",
            f"/api/projects/{pid}",
            f"/api/projects/{pid}/health",
            f"/api/projects/{pid}/model-lock",
            f"/api/projects/{pid}/agents",
            f"/api/projects/{pid}/delegations",
            f"/api/projects/{pid}/activity?limit=500",
            f"/api/projects/{pid}/documents",
            f"/api/projects/{pid}/documents/IDEA.md",
            f"/api/projects/{pid}/documents/{info.extra['canary_doc_id']}",
        ]
        bodies: dict[str, Response] = {}
        for path in endpoints:
            with self.subTest(canary_endpoint=path):
                response = self.request(server, "GET", path)
                bodies[path] = response
                self.assertIn(response.status, (200, 503), msg=f"{path}: {response.status}")
                self.assert_security_headers(response)
                self.assert_no_forbidden_text(response.body, forbidden)
                if response.header("content-type") == http_module.HTTP_JSON_CONTENT_TYPE:
                    self.assert_no_sensitive_structure(response.json())
                if path.endswith("/documents/IDEA.md") or path.endswith(
                    info.extra["canary_doc_id"]
                ):
                    self.assertEqual(response.status, 200)
                    self.assertIn("ses_<redacted>", response.text())
                    self.assertIn("<token-path>", response.text())
                    self.assertIn("<redacted-session>", response.text())
                if path.endswith("/activity?limit=500"):
                    text = response.text()
                    self.assertIn("ses_<redacted>", text)
                    self.assertIn("<redacted-session>", text)

        # HTML/static responses contain no canaries.
        for path in ("/", "/static/assets/app.css", "/static/assets/module.mjs"):
            response = self.request(server, "GET", path)
            self.assertEqual(response.status, 200)
            self.assert_security_headers(response)
            self.assert_no_forbidden_text(response.body, forbidden)

        # Error responses containing canaries in target/query are sanitized.
        error_targets = [
            f"/api/projects/{fixtures.CANARY_SES_SESSION}/activity",
            f"/api/projects/{fixtures.CANARY_NON_SES_SESSION}",
            f"/api/health?token={fixtures.CANARY_TOKEN}&session_id={fixtures.CANARY_NON_SES_SESSION}",
            f"/api/projects/{fixtures.CANARY_SES_SESSION}/../{fixtures.CANARY_NON_SES_SOURCE}",
            f"/api/projects/{pid}/documents/state.json",
            f"/api/projects/{pid}/documents/.opencode%2fplugins%2f.runtime-token",
        ]
        host = f"127.0.0.1:{server.port}"
        for target in error_targets:
            with self.subTest(canary_error=target):
                response = parse_raw_response(
                    raw_exchange(
                        server.port,
                        f"GET {target} HTTP/1.1\r\nHost: {host}\r\n\r\n".encode(
                            "latin-1"
                        ),
                    )
                )
                self.assertGreaterEqual(response.status, 400)
                self.assert_security_headers(response)
                self.assert_no_forbidden_text(response.body, forbidden)
                self.assertNotIn("session_id=", response.text())
                self.assertNotIn("token=", response.text())
                if response.header("content-type") == http_module.HTTP_JSON_CONTENT_TYPE:
                    self.assert_no_sensitive_structure(response.json())

        # SSE connected + state_changed frames contain no canaries.
        raw_get = raw_payload(
            "GET", f"/api/projects/{pid}/events", host=host
        )
        sock, status, headers, rest = open_sse_socket(server.port, raw_get)
        try:
            self.assertEqual(status, 200)
            self.assert_security_headers(Response(status, headers, rest))
            self.assert_no_forbidden_text(rest, forbidden)
            frame_end = rest.find(b"\n\n")
            self.assertNotEqual(frame_end, -1)
            first = parse_sse_frame(rest[: frame_end + 2])
            self.assertEqual(first.get("event"), "connected")
            state_path = root / ".autonomous" / "projects" / pid / "state.json"
            state = read_json(state_path)
            state["history"].append(
                {
                    "at": "2026-12-30T12:04:50+00:00",
                    "event": "task_progress",
                    "details": {
                        "session": fixtures.CANARY_NON_SES_SESSION,
                        "session_id": fixtures.CANARY_SES_SESSION,
                        "note": info.extra["canary_dirty"],
                    },
                }
            )
            write_json(state_path, state)
            buf = rest[frame_end + 2 :]
            deadline = time.monotonic() + 3.0
            state_changed = None
            while time.monotonic() < deadline:
                while b"\n\n" in buf:
                    raw_frame, _sep, buf = buf.partition(b"\n\n")
                    frame = parse_sse_frame(raw_frame + b"\n\n")
                    self.assert_no_forbidden_text(raw_frame, forbidden)
                    if frame.get("event") == "state_changed":
                        state_changed = frame
                        break
                if state_changed is not None:
                    break
                sock.settimeout(max(0.05, deadline - time.monotonic()))
                chunk = sock.recv(4096)
                if not chunk:
                    break
                buf += chunk
            self.assertIsNotNone(state_changed, "expected state_changed frame")
        finally:
            sock.close()
        self.assertTrue(wait_until(lambda: broker.connection_count(pid) == 0, timeout=4.0))
        self.assertTrue(wait_until(lambda: broker.poller_count() == 0, timeout=4.0))
        self.assertTrue(server.wait_for_idle(timeout=4.0))

        # Logs contain no canaries, query secrets, absolute paths or token keys.
        self.assertTrue(wait_until(lambda: logs.getvalue().strip() != "", timeout=2.0))
        log_text = logs.getvalue()
        self.assert_no_forbidden_text(log_text, forbidden)
        self.assertNotIn("session_id=", log_text)
        self.assertNotIn("token=", log_text)
        for line in log_text.splitlines():
            self.assertTrue(line.startswith("dashboard: "), line)
            self.assertNotIn("\r", line)
            self.assertNotIn("\n", line)

    def test_canary_session_and_control_sequences_in_path_query_never_logged(self) -> None:
        root = self.make_temp_dir("phase2-sec-log-canary-")
        info = build_canary_root(root)
        pid = info.project_id
        logs = io.StringIO()
        server = self.start_server(data_root=root, log_stream=logs)
        host = f"127.0.0.1:{server.port}"
        canaries = [
            fixtures.CANARY_SES_SESSION,
            fixtures.CANARY_NON_SES_SESSION,
            fixtures.CANARY_NON_SES_SOURCE,
            fixtures.CANARY_TOKEN,
            info.token_sha256,
        ]
        targets = [
            f"/api/projects/{fixtures.CANARY_SES_SESSION}",
            f"/api/projects/{fixtures.CANARY_NON_SES_SESSION}/activity?limit=5&token={fixtures.CANARY_TOKEN}&session_id={fixtures.CANARY_NON_SES_SESSION}",
            f"/api/health?token={fixtures.CANARY_TOKEN}&session_id={fixtures.CANARY_SES_SESSION}",
            f"/api/{fixtures.CANARY_SES_SESSION}/../{fixtures.CANARY_NON_SES_SOURCE}?secret={fixtures.CANARY_TOKEN}",
            f"/static/..%2f{fixtures.CANARY_NON_SES_SESSION}",
            f"/unknown/{fixtures.CANARY_NON_SES_SOURCE}?token={fixtures.CANARY_TOKEN}",
            f"/api/projects/{pid}/activity?type=Bad&session={fixtures.CANARY_NON_SES_SESSION}",
        ]
        for target in targets:
            with self.subTest(target=target):
                response = parse_raw_response(
                    raw_exchange(
                        server.port,
                        f"GET {target} HTTP/1.1\r\nHost: {host}\r\n\r\n".encode(
                            "latin-1"
                        ),
                    )
                )
                self.assertIn(response.status, (400, 404))
                self.assert_security_headers(response)
                self.assert_no_forbidden_text(response.body, canaries)
        # Raw control-character request line with a canary never reaches logs.
        control_resp = parse_raw_response(
            raw_exchange(
                server.port,
                (
                    f"GET /api/health?x=\x01{fixtures.CANARY_SES_SESSION} HTTP/1.1\r\n"
                    f"Host: {host}\r\n\r\n"
                ).encode("latin-1"),
            )
        )
        self.assertEqual(control_resp.status, 400)
        self.assert_no_forbidden_text(control_resp.body, canaries)
        # Mutating method with canary path/query is rejected before logging.
        post_canary = parse_raw_response(
            raw_exchange(
                server.port,
                raw_payload(
                    "POST",
                    f"/api/projects/{fixtures.CANARY_NON_SES_SESSION}/approve"
                    f"?token={fixtures.CANARY_TOKEN}",
                    host=host,
                ),
            )
        )
        self.assertEqual(post_canary.status, 405)
        self.assert_no_forbidden_text(post_canary.body, canaries)
        self.assertTrue(
            wait_until(
                lambda: logs.getvalue().count("dashboard: ") >= len(targets), timeout=2.0
            )
        )
        log_text = logs.getvalue()
        self.assert_no_forbidden_text(log_text, canaries)
        self.assertNotIn("token=", log_text)
        self.assertNotIn("session_id=", log_text)
        self.assertNotIn("session=", log_text)
        self.assertNotIn("secret=", log_text)
        self.assertNotIn(str(root), log_text)
        self.assertNotIn("plugin_token_sha256", log_text)
        self.assertTrue(log_text)
        for line in log_text.splitlines():
            self.assertTrue(line.startswith("dashboard: "), line)
            self.assertNotIn("\r", line)
            self.assertNotIn("\t", line)
            self.assertNotIn("..", line)


# --------------------------------------------------------------------------- static + dynamic audit


class AuditTests(SecurityTestBase):
    SECRET_MARKERS = (
        ".runtime-token",
        ".env",
        ".netrc",
        ".npmrc",
        "secrets.yaml",
        "secrets.yml",
        "credentials.json",
        ".aws/credentials",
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

    @staticmethod
    def _call_name(node: ast.AST) -> str:
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.Attribute):
            if isinstance(node.value, ast.Name):
                return f"{node.value.id}.{node.attr}"
            return node.attr
        return ""

    def test_static_ast_audit_no_token_secret_io_stat_or_opencode_content_read(self) -> None:
        dashboard_dir = Path(__file__).resolve().parents[1]
        modules = sorted(dashboard_dir.glob("*.py"))
        self.assertIn(dashboard_dir / "http.py", modules)
        self.assertIn(dashboard_dir / "orchctl_adapter.py", modules)
        allowed_secret_literal_modules = {"paths.py", "redaction.py", "errors.py"}
        allowed_os_open_modules = {"paths.py"}
        allowed_metadata_stat_modules = {"paths.py", "orchctl_adapter.py"}
        content_open_names = {
            "open",
            "io.open",
            "builtins.open",
            "path.open",
            "read_text",
            "read_bytes",
        }
        stat_names = {
            "os.stat",
            "os.lstat",
            "os.scandir",
            "os.listdir",
            "stat",
            "lstat",
            "scandir",
            "listdir",
        }
        violations: list[str] = []
        for module_path in modules:
            source = module_path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(module_path))
            docstring_ids: set[int] = set()
            for node in ast.walk(tree):
                if isinstance(
                    node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
                ):
                    body = getattr(node, "body", [])
                    if (
                        body
                        and isinstance(body[0], ast.Expr)
                        and isinstance(body[0].value, ast.Constant)
                        and isinstance(body[0].value.value, str)
                    ):
                        docstring_ids.add(id(body[0].value))
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Constant)
                    and isinstance(node.value, str)
                    and id(node) not in docstring_ids
                ):
                    for marker in self.SECRET_MARKERS:
                        if marker in node.value and module_path.name not in allowed_secret_literal_modules:
                            violations.append(
                                f"{module_path.name}:{node.lineno}: secret literal {marker!r}"
                            )
                if not isinstance(node, ast.Call):
                    continue
                func_name = self._call_name(node.func)
                attr = getattr(node.func, "attr", "")
                if func_name == "os.open" or attr == "open" and isinstance(
                    node.func, ast.Attribute
                ) and func_name not in {"io.open"}:
                    if module_path.name not in allowed_os_open_modules:
                        violations.append(
                            f"{module_path.name}:{node.lineno}: direct open call {func_name or attr}"
                        )
                if func_name in {"open", "io.open", "builtins.open"} and module_path.name != "paths.py":
                    violations.append(
                        f"{module_path.name}:{node.lineno}: direct content open {func_name}"
                    )
                if func_name in {"read_text", "read_bytes"} or attr in {"read_text", "read_bytes"}:
                    violations.append(
                        f"{module_path.name}:{node.lineno}: direct content read .{attr}"
                    )
                if func_name in stat_names or attr in {"stat", "lstat", "scandir", "listdir"}:
                    if module_path.name not in allowed_metadata_stat_modules:
                        violations.append(
                            f"{module_path.name}:{node.lineno}: direct metadata call {func_name or attr}"
                        )
                if func_name in {"subprocess.Popen", "Popen", "os.system", "os.popen", "system", "popen"}:
                    if module_path.name != "orchctl_adapter.py":
                        violations.append(
                            f"{module_path.name}:{node.lineno}: process call {func_name}"
                        )
                    for keyword in node.keywords:
                        if (
                            keyword.arg == "shell"
                            and isinstance(keyword.value, ast.Constant)
                            and keyword.value.value is True
                        ):
                            violations.append(
                                f"{module_path.name}:{node.lineno}: shell=True forbidden"
                            )
                if func_name == "os.open" and module_path.name == "paths.py":
                    pass
        self.assertEqual(violations, [])

        # Explicitly verify only the audited safe helpers are used for reads.
        paths_source = (dashboard_dir / "paths.py").read_text(encoding="utf-8")
        self.assertIn("_reject_secret_path", paths_source)
        self.assertIn("_reject_forbidden_content_path", paths_source)
        self.assertIn("O_NOFOLLOW", paths_source)

        # Mutating orchctl subcommands are not reachable from production modules.
        forbidden_subcommands = (
            "task-assign",
            "task-result",
            "wave-start",
            "wave-accept",
            "plan-approve",
            "project-accept",
            "review-add",
            "finding-resolve",
            "replan",
            "model-migrate",
            "model-violation-resolve",
            "approval-request",
            "approval-grant",
            "init",
        )
        for module_path in modules:
            if module_path.name == "orchctl_adapter.py":
                continue
            source = module_path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(module_path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    for subcmd in forbidden_subcommands:
                        if node.value == subcmd:
                            self.fail(
                                f"{module_path.name}:{node.lineno}: mutating subcommand {subcmd!r}"
                            )

    def test_paths_helpers_reject_secret_token_and_opencode_content_before_io(self) -> None:
        root = self.make_temp_dir("phase2-sec-paths-")
        fixtures.build_healthy_root(root, task_count=3, wave_count=1, event_count=5)
        rejected_open = [
            fixtures.TOKEN_REL,
            ".env",
            ".env.local",
            "secrets.yaml",
            "credentials.json",
            ".netrc",
            "id_rsa",
            "server.key",
            ".opencode/agents/backend-engineer.md",
            ".opencode/plugins/model-lock.ts",
        ]
        for rel in rejected_open:
            with self.subTest(open_rel=rel):
                with mock.patch("os.open", side_effect=AssertionError("os.open called")), mock.patch(
                    "os.stat", side_effect=AssertionError("os.stat called")
                ), mock.patch("os.lstat", side_effect=AssertionError("os.lstat called")):
                    with self.assertRaises(paths.PathValidationError) as caught:
                        paths.open_regular_fd_no_follow(root, rel)
                    self.assertEqual(caught.exception.code, "secret_path_rejected")

        for rel in (
            fixtures.TOKEN_REL,
            ".env",
            "secrets.yaml",
            "credentials.json",
            ".netrc",
            "id_rsa",
            "server.key",
        ):
            with self.subTest(lstat_rel=rel):
                with mock.patch("os.open", side_effect=AssertionError("os.open called")), mock.patch(
                    "os.stat", side_effect=AssertionError("os.stat called")
                ), mock.patch("os.lstat", side_effect=AssertionError("os.lstat called")):
                    with self.assertRaises(paths.PathValidationError) as caught:
                        paths.lstat_no_follow(root, rel)
                    self.assertEqual(caught.exception.code, "secret_path_rejected")

    def test_instrumented_server_never_opens_reads_or_stats_token_secret_or_opencode_contents(self) -> None:
        root = self.make_temp_dir("phase2-sec-audit-")
        info = fixtures.build_variant_root(root, "canary")
        pid = info.project_id
        self.assertEqual(info.extra["token_mode"] & stat.S_IRUSR, stat.S_IRUSR)
        static_root = self.make_static_root()
        server = self.start_server(data_root=root, static_root=static_root)
        log_stream = server.logger.stream

        records: list[tuple[str, str, int | None]] = []
        records_lock = threading.Lock()
        root_text = str(root)
        cwd = os.getcwd()
        orig_readlink = os.readlink
        orig_os_open = os.open
        orig_os_stat = os.stat
        orig_os_lstat = os.lstat
        orig_os_scandir = os.scandir
        orig_os_listdir = os.listdir
        orig_builtin_open = builtins.open
        orig_io_open = io.open
        path_names = ("open", "read_text", "read_bytes", "stat", "lstat")
        orig_path_methods = {name: getattr(Path, name) for name in path_names}

        def resolve_target(value: Any, dir_fd: Any = None) -> str:
            if isinstance(value, int):
                try:
                    return os.path.normpath(orig_readlink(f"/proc/self/fd/{value}"))
                except OSError:
                    return f"<fd:{value}>"
            try:
                text = os.fspath(value)
            except TypeError:
                text = repr(value)
            if isinstance(text, bytes):
                text = text.decode("utf-8", "replace")
            if dir_fd is not None:
                try:
                    base = orig_readlink(f"/proc/self/fd/{int(dir_fd)}")
                except OSError:
                    base = ""
                if not os.path.isabs(text):
                    text = os.path.join(base, text)
            elif not os.path.isabs(text):
                text = os.path.join(cwd, text)
            return os.path.normpath(text)

        def record(kind: str, target: Any, *, flags: int | None = None, dir_fd: Any = None) -> None:
            resolved = resolve_target(target, dir_fd)
            with records_lock:
                records.append((kind, resolved, flags))

        def rec_os_open(path: Any, *args: Any, **kwargs: Any) -> Any:
            flags = args[0] if args else kwargs.get("flags")
            record("os.open", path, flags=flags, dir_fd=kwargs.get("dir_fd"))
            return orig_os_open(path, *args, **kwargs)

        def rec_os_stat(path: Any, *args: Any, **kwargs: Any) -> Any:
            record("stat", path, dir_fd=kwargs.get("dir_fd"))
            return orig_os_stat(path, *args, **kwargs)

        def rec_os_lstat(path: Any, *args: Any, **kwargs: Any) -> Any:
            record("lstat", path, dir_fd=kwargs.get("dir_fd"))
            return orig_os_lstat(path, *args, **kwargs)

        def rec_os_scandir(path: Any = ".", *args: Any, **kwargs: Any) -> Any:
            record("scandir", path)
            return orig_os_scandir(path, *args, **kwargs)

        def rec_os_listdir(path: Any = ".", *args: Any, **kwargs: Any) -> Any:
            record("listdir", path)
            return orig_os_listdir(path, *args, **kwargs)

        def rec_open(file: Any, *args: Any, **kwargs: Any) -> Any:
            mode = args[0] if args else kwargs.get("mode", "r")
            record("open", file, flags=None)
            del mode
            return orig_builtin_open(file, *args, **kwargs)

        def rec_io_open(file: Any, *args: Any, **kwargs: Any) -> Any:
            record("io.open", file)
            return orig_io_open(file, *args, **kwargs)

        wrappers: dict[str, Any] = {}
        for name, orig in orig_path_methods.items():

            def make_wrapper(method_name: str, original: Any) -> Any:
                def wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
                    record(f"path.{method_name}", self)
                    return original(self, *args, **kwargs)

                return wrapper

            wrappers[name] = make_wrapper(name, orig)

        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(os, "open", rec_os_open))
            stack.enter_context(mock.patch.object(os, "stat", rec_os_stat))
            stack.enter_context(mock.patch.object(os, "lstat", rec_os_lstat))
            stack.enter_context(mock.patch.object(os, "scandir", rec_os_scandir))
            stack.enter_context(mock.patch.object(os, "listdir", rec_os_listdir))
            stack.enter_context(mock.patch.object(builtins, "open", rec_open))
            stack.enter_context(mock.patch.object(io, "open", rec_io_open))
            for name, wrapper in wrappers.items():
                stack.enter_context(mock.patch.object(Path, name, wrapper))
            # Exercise every read route, including engine-backed endpoints.
            for path in (
                "/api/health",
                "/api/projects",
                f"/api/projects/{pid}",
                f"/api/projects/{pid}/health",
                f"/api/projects/{pid}/model-lock",
                f"/api/projects/{pid}/agents",
                f"/api/projects/{pid}/delegations",
                f"/api/projects/{pid}/activity?limit=5",
                f"/api/projects/{pid}/documents",
                f"/api/projects/{pid}/documents/IDEA.md",
                "/",
                "/static/assets/app.css",
            ):
                response = self.request(server, "GET", path)
                self.assertIn(response.status, (200, 503), msg=f"{path}: {response.status}")
                self.assert_security_headers(response)
            host = f"127.0.0.1:{server.port}"
            sock, status, _headers, _rest = open_sse_socket(
                server.port,
                raw_payload("GET", f"/api/projects/{pid}/events", host=host),
            )
            try:
                self.assertEqual(status, 200)
            finally:
                sock.close()
            self.assertTrue(wait_until(lambda: server.broker.connection_count(pid) == 0, timeout=4.0))
            self.assertTrue(wait_until(lambda: server.broker.poller_count() == 0, timeout=4.0))
            self.assertTrue(server.wait_for_idle(timeout=4.0))

        self.assertTrue(records, "instrumentation must observe file operations")
        target_texts = [target for _kind, target, _flags in records]
        self.assertTrue(any("state.json" in target for target in target_texts))
        self.assertTrue(
            any(".opencode/agents" in target for target in target_texts),
            "expected allowed non-secret metadata access to fingerprint inputs",
        )
        root_prefix = root_text + os.sep
        for kind, target, flags in records:
            with self.subTest(kind=kind, target=target):
                self.assertNotIn(".runtime-token", target)
                self.assertFalse(paths.is_secret_path(target))
                rel = os.path.relpath(target, root_text) if (
                    target == root_text or target.startswith(root_prefix)
                ) else None
                if rel is not None:
                    self.assertFalse(paths.is_secret_path(rel))
                if rel is not None and (
                    rel == ".opencode" or rel.startswith(".opencode" + os.sep)
                ):
                    if kind == "os.open":
                        is_directory = bool(
                            isinstance(flags, int) and (flags & getattr(os, "O_DIRECTORY", 0))
                        )
                        self.assertTrue(
                            is_directory,
                            f"non-directory os.open under .opencode: {rel} flags={flags}",
                        )
                    elif kind in {
                        "open",
                        "io.open",
                        "path.open",
                        "path.read_text",
                        "path.read_bytes",
                    }:
                        self.fail(f"content open under .opencode: {kind} {rel}")
        # No canary/token canary leaked into the response logs during the audit.
        self.assertNotIn(fixtures.CANARY_TOKEN, log_stream.getvalue())
        self.assertNotIn(".runtime-token", log_stream.getvalue())

    def test_symlinked_fingerprint_inputs_rejected_before_spawn(self) -> None:
        variants = ("symlink-agent", "symlink-plugin", "symlink-opencode-json")
        for variant in variants:
            with self.subTest(variant=variant):
                root = self.make_temp_dir(f"phase2-sec-fp-{variant}-")
                info = fixtures.build_variant_root(root, variant)
                target = info.extra["target"]
                target.write_text(
                    target.read_text(encoding="utf-8") + "\nSYMLINK-TARGET-OUTSIDE\n",
                    encoding="utf-8",
                )
                with self.assertRaises(paths.PathValidationError) as caught:
                    orchctl_adapter.compute_input_fingerprint(root, info.project_id)
                self.assertEqual(caught.exception.code, "symlink_rejected")
                server = self.start_server(data_root=root)
                response = self.request(
                    server, "GET", f"/api/projects/{info.project_id}/health"
                )
                env = self.assert_json_error(
                    response,
                    503,
                    "engine_degraded",
                    revision="sha256:"
                    + hashlib.sha256(info.state_path.read_bytes()).hexdigest(),
                    forbidden=[str(root), "SYMLINK-TARGET-OUTSIDE", "Traceback"],
                )
                self.assertEqual(env["error"]["details"]["reason"], "symlink_rejected")
                self.assertEqual(server.adapter.spawn_count, 0)

        # Symlinked root config and catalog are also rejected fingerprint inputs.
        for rel in ("orchestration/config.json", "orchestration/agent-catalog.json"):
            with self.subTest(fingerprint_input=rel):
                root = self.make_temp_dir("phase2-sec-fp-root-")
                info = fixtures.build_healthy_root(root, task_count=3, wave_count=1, event_count=5)
                path = root / rel
                outside = root / ("outside-" + path.name)
                outside.write_bytes(path.read_bytes())
                outside.write_text(outside.read_text(encoding="utf-8") + "\nSYMLINK-TARGET-OUTSIDE\n", encoding="utf-8")
                path.unlink()
                path.symlink_to(outside)
                with self.assertRaises(paths.PathValidationError) as caught:
                    orchctl_adapter.compute_input_fingerprint(root, info.project_id)
                self.assertEqual(caught.exception.code, "symlink_rejected")
                server = self.start_server(data_root=root)
                response = self.request(
                    server, "GET", f"/api/projects/{info.project_id}/health"
                )
                env = self.assert_json_error(
                    response,
                    503,
                    "engine_degraded",
                    revision="sha256:"
                    + hashlib.sha256(info.state_path.read_bytes()).hexdigest(),
                    forbidden=[str(root), "SYMLINK-TARGET-OUTSIDE", "Traceback"],
                )
                self.assertEqual(env["error"]["details"]["reason"], "symlink_rejected")
                self.assertEqual(server.adapter.spawn_count, 0)


if __name__ == "__main__":
    unittest.main()
